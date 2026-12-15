"""人工复核队列、版本编辑、预览、撤销重做与人工确权服务。"""
from __future__ import annotations

import copy
import hashlib
import io
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.algorithms.config import ImageConfig
from app.algorithms.errors import (
    AlgorithmError,
    GeometryValidationError,
    OperationRenderError,
)
from app.algorithms.operations import render_operation_chain, suggest_perspective
from app.algorithms.preprocessing import decode_source
from app.core.config import Settings
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.core.logging import request_id_context
from app.core.security import ensure_utc, isoformat, sanitize_audit_value, utc_now
from app.models import (
    Asset,
    AssetVersion,
    Candidate,
    IdempotencyRecord,
    Pattern,
    RecognitionAttempt,
    RecognitionTask,
    ReviewAction,
    Sample,
    SamplePattern,
    User,
    new_uuid,
)
from app.repositories.common import paginate
from app.schemas.review_v1 import normalize_operations
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult, request_hash
from app.services.tasks import (
    _active_reviewer,
    _check_lock,
    _public_json,
    _require_status,
    _transition_task,
    get_task_for_actor,
    task_dict,
    version_dict,
)
from app.storage.local import LocalStorage, StoredImage

_QUEUE_STATUSES = ("REVIEW_QUEUED", "REVIEWING", "RECOGNIZING_REVISION")
_REVIEWING = {"REVIEWING"}
_VERSION_OPERATION = "review_version_create"
_PREVIEW_OPERATION = "review_version_preview"
_CONFIRM_OPERATION = "review_confirm"
_DATA_ORIGINS = {"synthetic", "real", "mixed"}
_SPLITS = {"train", "validation", "test"}
_MAX_OPERATIONS = 64

_Handler = Callable[[], tuple[dict[str, Any], int, str | None, str | None]]


@dataclass(frozen=True)
class _VersionSnapshot:
    task_id: str
    base_version_id: str
    effective_asset_id: str
    storage_key: str
    content_sha256: str
    byte_size: int
    parent_chain: list[Any]
    root_version_id: str


class ReviewService:
    def __init__(
        self,
        settings: Settings,
        storage: LocalStorage,
        audit: AuditService,
        idempotency: IdempotencyService,
        assets: AssetService | None = None,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.audit = audit
        self.idempotency = idempotency
        self.assets = assets if assets is not None else AssetService()

    def review_queue(
        self,
        session: Session,
        actor: User,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        if actor.role not in {"admin", "reviewer"}:
            raise forbidden()
        statement = select(RecognitionTask).where(
            RecognitionTask.status.in_(_QUEUE_STATUSES)
        )
        if actor.role == "reviewer":
            statement = statement.where(RecognitionTask.assignee_user_id == actor.id)
        result = paginate(
            session,
            statement.order_by(
                RecognitionTask.priority.desc(),
                RecognitionTask.created_at.asc(),
                RecognitionTask.id.asc(),
            ),
            page,
            page_size,
        )
        items = [
            task_dict(
                session,
                get_task_for_actor(session, actor, item.id, review=True),
            )
            for item in result.items
        ]
        return _public_json({**result.as_dict(), "items": items})

    def start(
        self,
        session: Session,
        actor: User,
        task_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {
            "task_id": task_id,
            "expected_lock_version": expected_lock_version,
        }

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id, review=True)
            _check_lock(task, expected_lock_version)
            _require_status(task, {"REVIEW_QUEUED"})
            if actor.role == "reviewer" and _active_reviewer(
                session, task.assignee_user_id
            ) is None:
                raise conflict(
                    "TASK_STATE_CONFLICT",
                    "任务尚未分派给启用的复核员，请先执行assign",
                )
            previous = task.status
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"REVIEW_QUEUED"},
                {"status": "REVIEWING"},
            )
            self._record_action(
                session,
                actor,
                task,
                "start",
                previous,
                task.status,
                expected_lock_version,
                task.lock_version,
                key,
                payload,
            )
            return task_dict(session, task, detail=True), 200, "task", task.id

        return self._execute_idempotent(
            session,
            actor,
            "review_start",
            key,
            payload,
            handler,
            "开始复核发生并发竞争，请重试",
        )

    def work_package(
        self,
        session: Session,
        actor: User,
        task_id: str,
    ) -> dict[str, Any]:
        task = get_task_for_actor(session, actor, task_id, review=True)
        task_data = task_dict(session, task, detail=True)
        current_version = task_data.get("current_version")
        attempt_data = task_data.get("current_attempt")
        candidates = attempt_data.get("candidates", []) if attempt_data else []

        patterns: list[dict[str, Any]] = []
        seen_patterns: set[str] = set()
        for candidate in candidates:
            pattern = candidate.get("pattern")
            if not pattern:
                continue
            pattern_id = str(pattern.get("pattern_id") or pattern.get("id") or "")
            if pattern_id and pattern_id not in seen_patterns:
                seen_patterns.add(pattern_id)
                patterns.append(pattern)

        versions = [
            version_dict(session, version, detail=True)
            for version in session.scalars(
                select(AssetVersion)
                .where(AssetVersion.task_id == task.id)
                .order_by(AssetVersion.version_no.asc(), AssetVersion.id.asc())
            ).all()
        ]
        actions = [
            _review_action_dict(action)
            for action in session.scalars(
                select(ReviewAction)
                .where(ReviewAction.task_id == task.id)
                .order_by(ReviewAction.created_at.asc(), ReviewAction.id.asc())
            ).all()
        ]
        return _public_json(
            {
                "task": task_data,
                "task_id": task.id,
                "status": task.status,
                "lock_version": task.lock_version,
                "original_asset": task_data.get("original_asset"),
                "current_version": current_version,
                "current_asset": (
                    current_version.get("asset") if current_version else None
                ),
                "current_attempt": attempt_data,
                "attempt": attempt_data,
                "candidates": candidates,
                "candidate_patterns": patterns,
                "patterns": patterns,
                "quality": attempt_data.get("quality", {}) if attempt_data else {},
                "diagnostics": (
                    attempt_data.get("diagnostics", {}) if attempt_data else {}
                ),
                "model": attempt_data.get("model", {}) if attempt_data else {},
                "warnings": attempt_data.get("warnings", []) if attempt_data else [],
                "versions": versions,
                "review_actions": actions,
                "actions": actions,
            }
        )

    def create_version(
        self,
        session: Session,
        actor: User,
        task_id: str,
        base_version_id: str,
        operations: Any,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        normalized = _normalized_operations(operations)
        base_version_id = str(base_version_id)
        payload = {
            "task_id": task_id,
            "base_version_id": base_version_id,
            "operations": normalized,
            "expected_lock_version": expected_lock_version,
        }
        stored: StoredImage | None = None
        adopted = False
        try:
            with session.begin():
                get_task_for_actor(session, actor, task_id, review=True)
                replay = self._idempotency_precheck(
                    session, actor, _VERSION_OPERATION, key, payload
                )
                if replay is not None:
                    return replay
                task = get_task_for_actor(session, actor, task_id, review=True)
                _require_status(task, _REVIEWING)
                _check_lock(task, expected_lock_version)
                snapshot = self._version_snapshot(session, task, base_version_id)

            stored, render_records = self._render_png(snapshot, normalized, "derived")

            def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                task = get_task_for_actor(session, actor, task_id, review=True)
                _require_status(task, _REVIEWING)
                _check_lock(task, expected_lock_version)
                current_snapshot = self._version_snapshot(
                    session, task, base_version_id
                )
                if current_snapshot != snapshot:
                    raise conflict(
                        "TASK_STATE_CONFLICT", "基线资产版本在渲染期间发生变化"
                    )

                previous = task.status
                version_id = new_uuid()

                version_no = (
                    session.scalar(
                        select(func.max(AssetVersion.version_no)).where(
                            AssetVersion.task_id == task.id
                        )
                    )
                    or 0
                ) + 1
                derived_asset = self.assets.create_image(
                    session, actor, stored, "derived"
                )
                version = AssetVersion(
                    id=version_id,
                    task_id=task.id,
                    parent_version_id=snapshot.base_version_id,
                    version_no=version_no,
                    root_version_id=snapshot.root_version_id,
                    base_asset_id=snapshot.effective_asset_id,
                    derived_asset_id=derived_asset.id,
                    operation_chain_json=copy.deepcopy(snapshot.parent_chain)
                    + copy.deepcopy(normalized),
                    content_sha256=stored.sha256,
                    created_by=actor.id,
                    creation_reason="edit",
                )
                session.add(version)
                session.flush()
                task = _transition_task(
                    session,
                    task.id,
                    expected_lock_version,
                    _REVIEWING,
                    {"current_asset_version_id": version_id},
                )
                action_payload = {
                    **payload,
                    "version_id": version.id,
                    "derived_asset_id": derived_asset.id,
                    "content_sha256": stored.sha256,
                    "operation_offset": len(snapshot.parent_chain),
                    "render_records": render_records,
                }
                self._record_action(
                    session,
                    actor,
                    task,
                    "edit",
                    previous,
                    task.status,
                    expected_lock_version,
                    task.lock_version,
                    key,
                    action_payload,
                    version_id=version.id,
                )
                return (
                    self._version_response(session, task, version),
                    201,
                    "asset_version",
                    version.id,
                )

            result = self._execute_idempotent(
                session,
                actor,
                _VERSION_OPERATION,
                key,
                payload,
                handler,
                "版本创建发生并发竞争，请重试",
            )
            adopted = not result.replay
            return result
        finally:
            if stored is not None and not adopted:
                self.storage.delete(stored.storage_key)

    def preview(
        self,
        session: Session,
        actor: User,
        task_id: str,
        base_version_id: str,
        operations: Any,
        key: str,
    ) -> OperationResult:
        normalized = _normalized_operations(operations)
        base_version_id = str(base_version_id)
        payload = {
            "task_id": task_id,
            "base_version_id": base_version_id,
            "operations": normalized,
        }
        stored: StoredImage | None = None
        adopted = False
        try:
            with session.begin():
                get_task_for_actor(session, actor, task_id, review=True)
                replay = self._idempotency_precheck(
                    session, actor, _PREVIEW_OPERATION, key, payload
                )
                if replay is not None:
                    return replay
                task = get_task_for_actor(session, actor, task_id, review=True)
                _require_status(task, _REVIEWING)
                snapshot = self._version_snapshot(session, task, base_version_id)

            stored, render_records = self._render_png(snapshot, normalized, "preview")

            def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
                task = get_task_for_actor(session, actor, task_id, review=True)
                _require_status(task, _REVIEWING)
                current_snapshot = self._version_snapshot(
                    session, task, base_version_id
                )
                if current_snapshot != snapshot:
                    raise conflict(
                        "TASK_STATE_CONFLICT", "基线资产版本在预览期间发生变化"
                    )
                version = session.scalar(
                    select(AssetVersion).where(
                        AssetVersion.id == base_version_id,
                        AssetVersion.task_id == task.id,
                    )
                )
                if version is None:
                    raise not_found("资产版本")
                previous_preview_asset_id = version.preview_asset_id

                preview_asset = self.assets.create_image(
                    session, actor, stored, "preview"
                )
                preview_asset_id = preview_asset.id
                occupied = session.execute(
                    update(AssetVersion)
                    .where(
                        AssetVersion.id == version.id,
                        AssetVersion.task_id == task.id,
                        AssetVersion.preview_asset_id == previous_preview_asset_id,
                    )
                    .values(preview_asset_id=preview_asset_id)
                )
                if occupied.rowcount != 1:
                    raise conflict(
                        "TASK_STATE_CONFLICT", "预览关联发生并发竞争，请重试"
                    )
                session.expire_all()
                task = session.get(RecognitionTask, task.id)
                version = session.get(AssetVersion, base_version_id)
                if task is None or version is None or version.task_id != task.id:
                    raise not_found("资产版本")

                action_payload = {
                    **payload,
                    "previous_preview_asset_id": previous_preview_asset_id,
                    "preview_asset_id": preview_asset_id,
                    "content_sha256": stored.sha256,
                    "operation_offset": len(snapshot.parent_chain),
                    "render_records": render_records,
                }
                self._record_action(
                    session,
                    actor,
                    task,
                    "preview",
                    task.status,
                    task.status,
                    task.lock_version,
                    task.lock_version,
                    key,
                    action_payload,
                    version_id=version.id,
                )
                version_data = version_dict(session, version, detail=True)
                data = {
                    "version": version_data,
                    "asset_version": version_data,
                    "preview_asset": version_data.get("preview_asset"),
                    "preview_asset_id": preview_asset_id,
                    "task": task_dict(session, task, detail=True),
                    "task_id": task.id,
                    "current_version_id": task.current_asset_version_id,
                    "current_asset_version_id": task.current_asset_version_id,
                    "current_attempt_id": task.current_attempt_id,
                    "lock_version": task.lock_version,
                }
                return _public_json(data), 200, "asset_version", version.id

            result = self._execute_idempotent(
                session,
                actor,
                _PREVIEW_OPERATION,
                key,
                payload,
                handler,
                "预览创建发生并发竞争，请重试",
            )
            adopted = not result.replay
            return result
        finally:
            if stored is not None and not adopted:
                self.storage.delete(stored.storage_key)

    def perspective_suggestions(
        self,
        session: Session,
        actor: User,
        task_id: str,
        asset_version_id: str,
    ) -> dict[str, Any]:
        version_id = str(asset_version_id)
        with session.begin():
            task = get_task_for_actor(session, actor, task_id, review=True)
            snapshot = self._version_snapshot(session, task, version_id)

        image = self._decode_snapshot(snapshot)
        try:
            suggestion, warning_items = suggest_perspective(image)
            suggestions = [suggestion.to_dict()] if suggestion is not None else []
            warnings = [item.to_dict() for item in warning_items]
            no_suggestion = suggestion is None
        except AlgorithmError as exc:
            suggestions = []
            warnings = [
                {
                    "code": exc.code,
                    "message": exc.message,
                    "details": _public_json(exc.details),
                }
            ]
            no_suggestion = True

        with session.begin():
            task = get_task_for_actor(session, actor, task_id, review=True)
            if self._version_snapshot(session, task, version_id) != snapshot:
                raise conflict(
                    "TASK_STATE_CONFLICT", "资产版本在透视建议计算期间发生变化"
                )
        return _public_json(
            {
                "task_id": task.id,
                "asset_version_id": version_id,
                "suggestions": suggestions,
                "perspective_suggestions": suggestions,
                "warnings": warnings,
                "no_suggestion": no_suggestion,
            }
        )

    def undo(
        self,
        session: Session,
        actor: User,
        task_id: str,
        target_version_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        return self._undo_redo(
            session,
            actor,
            task_id,
            target_version_id,
            expected_lock_version,
            key,
            "undo",
        )

    def redo(
        self,
        session: Session,
        actor: User,
        task_id: str,
        target_version_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        return self._undo_redo(
            session,
            actor,
            task_id,
            target_version_id,
            expected_lock_version,
            key,
            "redo",
        )

    def confirm(
        self,
        session: Session,
        actor: User,
        task_id: str,
        outcome: str,
        pattern_id: str | None,
        reason: str | None,
        expected_lock_version: int,
        asset_version_id: str,
        parent_attempt_id: str,
        add_to_sample: bool,
        key: str,
    ) -> OperationResult:
        if outcome not in {"confirmed", "unable_to_determine"}:
            raise bad_request("VALIDATION_ERROR", "outcome取值无效")
        if outcome == "confirmed" and pattern_id is None:
            raise bad_request("VALIDATION_ERROR", "confirmed outcome需要pattern_id")
        if outcome == "unable_to_determine":
            if pattern_id is not None:
                raise bad_request(
                    "VALIDATION_ERROR", "unable_to_determine要求pattern_id为None"
                )
            if not isinstance(reason, str) or not reason.strip():
                raise bad_request(
                    "VALIDATION_ERROR", "unable_to_determine要求非空reason"
                )
        if not isinstance(add_to_sample, bool):
            raise bad_request("VALIDATION_ERROR", "add_to_sample必须为布尔值")

        normalized_pattern_id = str(pattern_id) if pattern_id is not None else None
        version_id = str(asset_version_id)
        attempt_id = str(parent_attempt_id)
        payload = {
            "task_id": task_id,
            "outcome": outcome,
            "pattern_id": normalized_pattern_id,
            "reason": reason,
            "expected_lock_version": expected_lock_version,
            "asset_version_id": version_id,
            "parent_attempt_id": attempt_id,
            "add_to_sample": add_to_sample,
        }

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id, review=True)
            _require_status(task, _REVIEWING)
            _check_lock(task, expected_lock_version)
            attempt = session.scalar(
                select(RecognitionAttempt).where(
                    RecognitionAttempt.id == attempt_id,
                    RecognitionAttempt.task_id == task.id,
                )
            )
            if attempt is None:
                raise not_found("识别attempt")
            version = session.scalar(
                select(AssetVersion).where(
                    AssetVersion.id == version_id,
                    AssetVersion.task_id == task.id,
                )
            )
            if version is None:
                raise not_found("资产版本")
            if (
                attempt.status != "succeeded"
                or task.current_attempt_id != attempt.id
                or task.current_asset_version_id != version.id
                or attempt.input_asset_version_id != version.id
            ):
                raise conflict(
                    "TASK_STATE_CONFLICT",
                    "确认必须基于当前成功attempt及其对应的当前资产版本",
                    {
                        "current_attempt_id": task.current_attempt_id,
                        "current_asset_version_id": task.current_asset_version_id,
                        "attempt_status": attempt.status,
                        "attempt_input_asset_version_id": attempt.input_asset_version_id,
                    },
                )
            asset = self._effective_asset(session, version)
            if asset.sha256 != version.content_sha256:
                raise conflict(
                    "TASK_STATE_CONFLICT", "当前版本与有效资产的内容哈希不一致"
                )

            pattern: Pattern | None = None
            if outcome == "confirmed":
                pattern = session.get(Pattern, normalized_pattern_id)
                if (
                    pattern is None
                    or pattern.status != "active"
                    or pattern.deleted_at is not None
                ):
                    raise bad_request(
                        "VALIDATION_ERROR", "pattern_id必须对应启用且未删除的图案"
                    )

            now = utc_now()
            sample: Sample | None = None
            sample_reuse_reason: str | None = None
            action_type = "unable_to_determine"
            if outcome == "confirmed" and pattern is not None:
                top1 = session.scalar(
                    select(Candidate).where(
                        Candidate.attempt_id == attempt.id,
                        Candidate.rank == 1,
                    )
                )
                action_type = (
                    "confirm"
                    if top1 is not None and top1.pattern_id == pattern.id
                    else "reclassify"
                )
                if add_to_sample:
                    sample, sample_reuse_reason = self._sample_for_confirmation(
                        session,
                        actor,
                        task,
                        attempt,
                        version,
                        asset,
                        pattern,
                        now,
                    )

            previous = task.status
            result = session.execute(
                update(RecognitionTask)
                .where(
                    RecognitionTask.id == task.id,
                    RecognitionTask.lock_version == expected_lock_version,
                    RecognitionTask.status == "REVIEWING",
                    RecognitionTask.current_attempt_id == attempt.id,
                    RecognitionTask.current_asset_version_id == version.id,
                )
                .values(
                    status="COMPLETED",
                    final_outcome=outcome,
                    final_pattern_id=pattern.id if pattern else None,
                    confirmed_by=actor.id,
                    confirmed_at=now,
                    completed_at=now,
                    lock_version=expected_lock_version + 1,
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                session.expire_all()
                current = session.get(RecognitionTask, task.id)
                if current is None:
                    raise not_found("任务")
                _check_lock(current, expected_lock_version)
                _require_status(current, _REVIEWING)
                raise conflict("TASK_STATE_CONFLICT", "任务确认发生并发竞争")
            session.expire_all()
            task = session.get(RecognitionTask, task.id)
            if task is None:
                raise not_found("任务")

            action_payload = {
                **payload,
                "action_type": action_type,
                "sample_id": sample.id if sample else None,
                "sample_reuse_reason": sample_reuse_reason,
            }
            self._record_action(
                session,
                actor,
                task,
                action_type,
                previous,
                task.status,
                expected_lock_version,
                task.lock_version,
                key,
                action_payload,
                version_id=version.id,
                attempt_id=attempt.id,
            )
            task_data = task_dict(session, task, detail=True)
            if sample is not None:
                ineligible_reason = sample.ineligible_reason
            elif outcome == "unable_to_determine":
                ineligible_reason = "OUTCOME_UNABLE_TO_DETERMINE"
            else:
                ineligible_reason = None
            task_data.update(
                {
                    "task": dict(task_data),
                    "action_type": action_type,
                    "sample_id": sample.id if sample else None,
                    "sample_reuse_reason": sample_reuse_reason,
                    "training_eligible": (
                        sample.training_eligible if sample is not None else False
                    ),
                    "ineligible_reason": ineligible_reason,
                    "reflow_ineligible_reason": ineligible_reason,
                }
            )
            return _public_json(task_data), 200, "task", task.id

        return self._execute_idempotent(
            session,
            actor,
            _CONFIRM_OPERATION,
            key,
            payload,
            handler,
            "人工确认或样本回流发生并发竞争，请重试",
        )

    def _undo_redo(
        self,
        session: Session,
        actor: User,
        task_id: str,
        target_version_id: str,
        expected_lock_version: int,
        key: str,
        mode: Literal["undo", "redo"],
    ) -> OperationResult:
        target_id = str(target_version_id)
        payload = {
            "task_id": task_id,
            "target_version_id": target_id,
            "expected_lock_version": expected_lock_version,
        }
        operation = "review_undo" if mode == "undo" else "review_redo"

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id, review=True)
            _check_lock(task, expected_lock_version)
            _require_status(task, _REVIEWING)
            base_id = task.current_asset_version_id
            if base_id is None:
                raise conflict("TASK_STATE_CONFLICT", "任务缺少当前资产版本")
            base = session.scalar(
                select(AssetVersion).where(
                    AssetVersion.id == base_id,
                    AssetVersion.task_id == task.id,
                )
            )
            if base is None:
                raise not_found("资产版本")
            target = session.scalar(
                select(AssetVersion).where(
                    AssetVersion.id == target_id,
                    AssetVersion.task_id == task.id,
                )
            )
            if target is None:
                raise not_found("目标资产版本")

            if mode == "undo":
                if base.parent_version_id is None:
                    raise conflict("TASK_STATE_CONFLICT", "根版本不可撤销")
                if target.id != base.parent_version_id:
                    raise conflict(
                        "TASK_STATE_CONFLICT", "undo目标只能是当前版本的直接parent"
                    )
            elif target.parent_version_id != base.id:
                raise conflict(
                    "TASK_STATE_CONFLICT", "redo目标只能是当前版本的直接child"
                )

            previous = task.status
            result = session.execute(
                update(RecognitionTask)
                .where(
                    RecognitionTask.id == task.id,
                    RecognitionTask.lock_version == expected_lock_version,
                    RecognitionTask.status == "REVIEWING",
                    RecognitionTask.current_asset_version_id == base.id,
                )
                .values(
                    current_asset_version_id=target.id,
                    lock_version=expected_lock_version + 1,
                    updated_at=utc_now(),
                )
            )
            if result.rowcount != 1:
                session.expire_all()
                current = session.get(RecognitionTask, task.id)
                if current is None:
                    raise not_found("任务")
                _check_lock(current, expected_lock_version)
                _require_status(current, _REVIEWING)
                raise conflict("TASK_STATE_CONFLICT", "版本指针移动发生并发竞争")
            session.expire_all()
            task = session.get(RecognitionTask, task.id)
            if task is None:
                raise not_found("任务")

            action_payload = {**payload, "base_version_id": base.id}
            self._record_action(
                session,
                actor,
                task,
                mode,
                previous,
                task.status,
                expected_lock_version,
                task.lock_version,
                key,
                action_payload,
                version_id=target.id,
            )
            data = task_dict(session, task, detail=True)
            data.update(
                {
                    "base_version_id": base.id,
                    "target_version_id": target.id,
                    "current_version_id": task.current_asset_version_id,
                    "lock_version": task.lock_version,
                }
            )
            return _public_json(data), 200, "task", task.id

        return self._execute_idempotent(
            session,
            actor,
            operation,
            key,
            payload,
            handler,
            "撤销或重做发生并发竞争，请重试",
        )

    def _version_snapshot(
        self,
        session: Session,
        task: RecognitionTask,
        version_id: str,
    ) -> _VersionSnapshot:
        version = session.scalar(
            select(AssetVersion).where(
                AssetVersion.id == version_id,
                AssetVersion.task_id == task.id,
            )
        )
        if version is None:
            raise not_found("资产版本")
        asset = self._effective_asset(session, version)
        if version.content_sha256 != asset.sha256:
            raise conflict(
                "TASK_STATE_CONFLICT", "资产版本与有效资产的内容哈希不一致"
            )
        chain = copy.deepcopy(version.operation_chain_json or [])
        if not isinstance(chain, list):
            raise conflict("TASK_STATE_CONFLICT", "资产版本操作链不是有序列表")
        root_version_id = version.root_version_id
        if root_version_id is None and version.parent_version_id is None:
            root_version_id = version.id
        if root_version_id is None:
            raise conflict("TASK_STATE_CONFLICT", "资产版本缺少root_version_id")
        return _VersionSnapshot(
            task_id=task.id,
            base_version_id=version.id,
            effective_asset_id=asset.id,
            storage_key=asset.storage_key,
            content_sha256=asset.sha256,
            byte_size=asset.byte_size,
            parent_chain=chain,
            root_version_id=root_version_id,
        )

    @staticmethod
    def _effective_asset(session: Session, version: AssetVersion) -> Asset:
        asset = session.get(Asset, version.derived_asset_id or version.base_asset_id)
        if (
            asset is None
            or asset.status != "active"
            or asset.deleted_at is not None
        ):
            raise conflict(
                "TASK_STATE_CONFLICT", "资产版本没有可用的当前有效资产"
            )
        return asset

    def _decode_snapshot(self, snapshot: _VersionSnapshot) -> Any:
        data = self.storage.read_bytes(
            snapshot.storage_key, self.settings.max_upload_bytes
        )
        if (
            len(data) != snapshot.byte_size
            or hashlib.sha256(data).hexdigest() != snapshot.content_sha256
        ):
            raise conflict(
                "TASK_STATE_CONFLICT", "资产实际字节与持久化大小或SHA-256不一致"
            )
        try:
            source = decode_source(data, self._image_config())
        except AlgorithmError as exc:
            raise _algorithm_app_error(exc) from exc
        return source.image

    def _render_png(
        self,
        snapshot: _VersionSnapshot,
        operations: list[dict[str, Any]],
        kind: Literal["derived", "preview"],
    ) -> tuple[StoredImage, list[dict[str, Any]]]:
        source = self._decode_snapshot(snapshot)
        try:
            rendered, records = render_operation_chain(
                source, operations, self._image_config()
            )
        except AlgorithmError as exc:
            raise _algorithm_app_error(exc) from exc
        buffer = io.BytesIO()
        rendered.convert("RGBA").save(buffer, format="PNG")
        buffer.seek(0)
        stored = self.storage.store_image(
            buffer, f"{kind}-{snapshot.base_version_id}.png", kind
        )
        return stored, [record.to_dict() for record in records]

    def _image_config(self) -> ImageConfig:
        return ImageConfig(
            max_bytes=self.settings.max_upload_bytes,
            max_pixels=self.settings.max_image_pixels,
            composite_background=self.settings.alpha_channels,
        )

    def _idempotency_precheck(
        self,
        session: Session,
        actor: User,
        operation: str,
        key: str,
        payload: dict[str, Any],
    ) -> OperationResult | None:
        self.idempotency._validate_key(key)
        digest = request_hash(operation, payload)
        record = session.scalar(
            select(IdempotencyRecord).where(
                IdempotencyRecord.user_id == actor.id,
                IdempotencyRecord.operation == operation,
                IdempotencyRecord.idempotency_key == key,
            )
        )
        if record is None:
            return None
        if record.request_hash != digest:
            raise conflict(
                "IDEMPOTENCY_PAYLOAD_CONFLICT", "同一幂等键对应了不同请求内容"
            )
        if ensure_utc(record.expires_at) <= utc_now():
            session.delete(record)
            session.flush()
            return None
        self.audit.record(
            session,
            actor,
            f"{operation}.replay",
            record.resource_type,
            record.resource_id,
            details={"idempotency_key": key},
        )
        return OperationResult(
            _public_json(copy.deepcopy(record.response_json)),
            record.response_status,
            True,
        )

    def _execute_idempotent(
        self,
        session: Session,
        actor: User,
        operation: str,
        key: str,
        payload: dict[str, Any],
        handler: _Handler,
        conflict_message: str,
    ) -> OperationResult:
        session.expire_all()
        try:
            result = self.idempotency.execute(
                session, actor, operation, key, payload, handler
            )
        except IntegrityError as exc:

            session.rollback()
            raise conflict("TASK_STATE_CONFLICT", conflict_message) from exc
        return OperationResult(
            _public_json(result.data), result.status_code, result.replay
        )

    @staticmethod
    def _version_response(
        session: Session,
        task: RecognitionTask,
        version: AssetVersion,
    ) -> dict[str, Any]:
        version_data = version_dict(session, version, detail=True)
        return _public_json(
            {
                "version": version_data,
                "asset_version": version_data,
                "task": task_dict(session, task, detail=True),
                "task_id": task.id,
                "current_version_id": task.current_asset_version_id,
                "current_asset_version_id": task.current_asset_version_id,
                "lock_version": task.lock_version,
            }
        )

    def _sample_for_confirmation(
        self,
        session: Session,
        actor: User,
        task: RecognitionTask,
        attempt: RecognitionAttempt,
        version: AssetVersion,
        asset: Asset,
        pattern: Pattern,
        now: Any,
    ) -> tuple[Sample, str | None]:
        existing = session.scalar(
            select(Sample)
            .where(
                Sample.source_task_id == task.id,
                Sample.source_asset_version_id == version.id,
                Sample.deleted_at.is_(None),
            )
            .order_by(Sample.created_at.asc(), Sample.id.asc())
            .limit(1)
        )
        if existing is not None:
            primary_labels = list(
                session.scalars(
                    select(SamplePattern).where(
                        SamplePattern.sample_id == existing.id,
                        SamplePattern.label_role == "primary",
                        SamplePattern.deleted_at.is_(None),
                    )
                ).all()
            )
            if (
                existing.source_task_id != task.id
                or existing.source_attempt_id != attempt.id
                or existing.source_asset_version_id != version.id
                or existing.asset_id != asset.id
                or existing.sha256 != asset.sha256
                or existing.label_status != "confirmed"
                or len(primary_labels) != 1
                or primary_labels[0].pattern_id != pattern.id
                or primary_labels[0].confirmation_status != "confirmed"
            ):
                raise conflict(
                    "DUPLICATE_CONTENT",
                    "同来源任务和版本已存在谱系、资产或主标签不匹配的回流样本",
                )
            return existing, "EXISTING_SOURCE_VERSION_SAMPLE"

        governance = self._sample_governance(session, task)
        sample = Sample(
            id=new_uuid(),
            asset_id=asset.id,
            source_task_id=task.id,
            source_attempt_id=attempt.id,
            source_asset_version_id=version.id,
            physical_tile_id=governance["physical_tile_id"],
            capture_batch_id=governance["capture_batch_id"],
            variant=governance["variant"],
            split=governance["split"],
            source="review_reflow",
            data_origin=self._sample_data_origin(session, task),
            sha256=asset.sha256,
            label_status="confirmed",
            training_eligible=False,
            confirmed_by=actor.id,
            confirmed_at=now,
            governance_json=copy.deepcopy(governance),
        )
        session.add(sample)
        session.flush()
        session.add(
            SamplePattern(
                sample_id=sample.id,
                pattern_id=pattern.id,
                label_role="primary",
                mapping_source="review_reflow",
                confirmation_status="confirmed",
                confirmed_by=actor.id,
                confirmed_at=now,
            )
        )
        session.flush()
        missing = [
            field
            for field in ("physical_tile_id", "capture_batch_id", "split")
            if getattr(sample, field) is None
        ]
        reason: str | None = None
        if missing:
            reason = "ISOLATION_FIELDS_REQUIRED"
        elif self._has_isolation_conflict(session, sample):
            reason = "SPLIT_ISOLATION_CONFLICT"
        sample.training_eligible = reason is None
        sample.ineligible_reason = reason
        sample.governance_json = {
            **governance,
            "missing_governance_fields": missing,
        }
        session.flush()
        return sample, None

    @staticmethod
    def _sample_governance(
        session: Session, task: RecognitionTask
    ) -> dict[str, str | None]:
        original = session.get(Asset, task.original_asset_id)
        metadata = (
            original.metadata_json
            if original is not None and isinstance(original.metadata_json, dict)
            else {}
        )
        nested = metadata.get("governance")
        governance = nested if isinstance(nested, dict) else {}
        values: dict[str, str | None] = {}
        for field in ("physical_tile_id", "capture_batch_id", "variant", "split"):
            raw = governance[field] if field in governance else metadata.get(field)
            values[field] = raw.strip() or None if isinstance(raw, str) else None
        if values["split"] not in _SPLITS:
            values["split"] = None
        return values

    @staticmethod
    def _sample_data_origin(session: Session, task: RecognitionTask) -> str:
        original = session.get(Asset, task.original_asset_id)
        metadata = (
            original.metadata_json
            if original is not None and isinstance(original.metadata_json, dict)
            else {}
        )
        origin = metadata.get("data_origin")
        return origin if origin in _DATA_ORIGINS else "real"

    @staticmethod
    def _has_isolation_conflict(session: Session, sample: Sample) -> bool:
        conditions = []
        if sample.physical_tile_id:
            conditions.append(Sample.physical_tile_id == sample.physical_tile_id)
        if sample.capture_batch_id:
            conditions.append(Sample.capture_batch_id == sample.capture_batch_id)
        if not conditions:
            return False
        return (
            session.scalar(
                select(Sample.id)
                .where(
                    Sample.id != sample.id,
                    Sample.deleted_at.is_(None),
                    Sample.training_eligible.is_(True),
                    Sample.split != sample.split,
                    or_(*conditions),
                )
                .limit(1)
            )
            is not None
        )

    def _record_action(
        self,
        session: Session,
        actor: User,
        task: RecognitionTask,
        action_type: str,
        from_status: str | None,
        to_status: str | None,
        from_lock_version: int | None,
        to_lock_version: int | None,
        key: str | None,
        payload: dict[str, Any],
        version_id: str | None = None,
        attempt_id: str | None = None,
    ) -> None:
        clean_payload = _public_json(sanitize_audit_value(payload))
        session.add(
            ReviewAction(
                id=new_uuid(),
                task_id=task.id,
                attempt_id=attempt_id,
                asset_version_id=version_id,
                actor_user_id=actor.id,
                action_type=action_type,
                from_status=from_status,
                to_status=to_status,
                from_lock_version=from_lock_version,
                to_lock_version=to_lock_version,
                payload_json=clean_payload,
                request_id=request_id_context.get() or None,
                idempotency_key=key,
            )
        )
        self.audit.record(
            session,
            actor,
            f"review.{action_type}",
            "task",
            task.id,
            details=clean_payload,
        )


def _review_action_dict(action: ReviewAction) -> dict[str, Any]:
    payload = _public_json(action.payload_json or {})
    return _public_json(
        {
            "action_id": action.id,
            "id": action.id,
            "task_id": action.task_id,
            "attempt_id": action.attempt_id,
            "asset_version_id": action.asset_version_id,
            "version_id": action.asset_version_id,
            "actor_user_id": action.actor_user_id,
            "action_type": action.action_type,
            "from_status": action.from_status,
            "to_status": action.to_status,
            "from_lock_version": action.from_lock_version,
            "to_lock_version": action.to_lock_version,
            "payload": payload,
            "payload_json": payload,
            "undo_of_action_id": action.undo_of_action_id,
            "request_id": action.request_id,
            "idempotency_key": action.idempotency_key,
            "created_at": isoformat(action.created_at),
        }
    )


def _normalized_operations(operations: Any) -> list[dict[str, Any]]:
    try:
        normalized = normalize_operations(operations)
        if len(normalized) > _MAX_OPERATIONS:
            raise ValueError("too many operations")
        return normalized
    except (ValidationError, TypeError, ValueError) as exc:
        raise bad_request("VALIDATION_ERROR", "操作链不符合review.v1几何契约") from exc


def _algorithm_app_error(error: AlgorithmError) -> AppError:
    details = _public_json(error.details)
    if isinstance(error, GeometryValidationError):
        return AppError(400, "VALIDATION_ERROR", error.message, details)
    if isinstance(error, OperationRenderError):
        return AppError(422, "PREVIEW_RENDER_FAILED", error.message, details)
    if error.code in {"IMAGE_TOO_LARGE", "IMAGE_PIXEL_LIMIT_EXCEEDED"}:
        return AppError(413, error.code, error.message, details)
    if error.code in {
        "IMAGE_DECODE_FAILED",
        "IMAGE_UNSUPPORTED",
        "NO_VALID_DESCRIPTORS",
        "MODEL_ARTIFACT_INVALID",
        "COVARIANCE_NUMERICALLY_UNSTABLE",
        "REAL_DATA_MAPPING_REQUIRED",
        "IMPORT_MAPPING_INVALID",
    }:
        return AppError(400, error.code, error.message, details)
    return AppError(500, "INTERNAL_ERROR", "图像算法处理失败")


__all__ = ["ReviewService"]