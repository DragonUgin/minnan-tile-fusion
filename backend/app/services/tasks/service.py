"""识别任务服务实现：创建、查询、分配、复核流转与识别收尾。"""

import copy
import io
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, BinaryIO

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.algorithms.preprocessing import normalize_upload_image
from app.cleaning.locate import CleaningNeedsVlm
from app.cleaning.pipeline import CleanUpload
from app.cleaning.quad import CleaningError
from app.core.errors import bad_request, conflict, forbidden, not_found
from app.core.logging import request_id_context
from app.core.security import sanitize_audit_value, utc_now
from app.db.session import SessionLocal
from app.models import (
    Asset,
    AssetVersion,
    CleaningJob,
    ConfigVersion,
    ModelVersion,
    RecognitionAttempt,
    RecognitionTask,
    ReviewAction,
    User,
    new_uuid,
)
from app.repositories.common import paginate
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.cleaning import CleaningService
from app.services.idempotency import IdempotencyService, OperationResult, request_hash
from app.storage.local import LocalStorage, StoredImage

from .constants import (
    _ACTIVE_ATTEMPT_STATUSES,
    _CANCELLABLE_STATUSES,
    _RECOGNIZING_STATUSES,
)
from .metadata import _normalize_description, parse_client_metadata
from .serializers import (
    _attempt_response,
    _public_json,
    attempt_dict,
    cleaning_job_dict,
    task_dict,
    version_dict,
)
from .state import (
    _active_attempt_ids,
    _active_reviewer,
    _check_lock,
    _is_revision_lineage,
    _require_role,
    _require_status,
    _retry_return_status,
    _root_version,
    _task_by_content,
    _task_by_key,
    _transition_task,
    get_task_for_actor,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CreateTaskResult:
    data: dict[str, Any]
    status_code: int
    replay: bool = False
    attempt_id: str | None = None


class TaskService:
    def __init__(
        self,
        storage: LocalStorage,
        audit: AuditService,
        idempotency: IdempotencyService,
    ) -> None:
        self.storage = storage
        self.audit = audit
        self.idempotency = idempotency

    def create(
        self,
        session: Session,
        actor: User,
        stream: BinaryIO,
        filename: str | None,
        client_metadata: str | None,
        key: str,
        description: str | None = None,
        quad: list[list[float]] | None = None,
        clean_mode: str | None = None,
    ) -> CreateTaskResult:
        if actor.role not in {"user", "admin"}:
            raise forbidden("Reviewer不能创建识别任务")
        if clean_mode is None:
            clean_mode = "manual" if quad is not None else "none"
        if clean_mode not in {"auto", "manual", "none"}:
            raise bad_request("CLEANING_INVALID", "clean_mode 必须是 auto、manual 或 none")
        if clean_mode == "manual" and quad is None:
            raise bad_request("CLEANING_INVALID", "manual 模式必须提供 quad")

        self.idempotency._validate_key(key)
        metadata = parse_client_metadata(client_metadata)
        description = _normalize_description(description)
        raw_upload = self.storage.receive_bytes(stream, self.storage.max_upload_bytes)
        normalized_upload, ingest_meta = normalize_upload_image(raw_upload)
        stored = self.storage.store_image(io.BytesIO(normalized_upload), filename, "original")
        cleaned: CleanUpload | None = None
        cleaned_stored: StoredImage | None = None
        payload = {
            "client_metadata": metadata,
            "description": description,
            "quad": quad,
            "clean_mode": clean_mode,
        }
        adopted = False
        try:
            if clean_mode == "manual":
                cleaned, cleaned_stored = self._clean_upload(stored, filename, quad)
            digest = request_hash("create_task", payload, cleaned_stored.sha256 if cleaned_stored else stored.sha256)
            try:
                with session.begin():
                    existing = _task_by_key(session, actor.id, key)
                    if existing is not None:
                        return self._reuse_create(
                            session, actor, existing, key, digest, metadata, replay=True
                        )
                    existing = _task_by_content(session, actor.id, stored.sha256)
                    if existing is not None:
                        return self._reuse_create(
                            session, actor, existing, key, digest, metadata, replay=False
                        )
                    result = self._create_new(
                        session,
                        actor,
                        stored,
                        key,
                        digest,
                        payload,
                        metadata,
                        description,
                        cleaned=cleaned,
                        cleaned_stored=cleaned_stored,
                        clean_mode=clean_mode,
                    )
                adopted = True
                return result
            except IntegrityError as exc:
                session.rollback()
                with session.begin():
                    existing = _task_by_key(session, actor.id, key)
                    if existing is not None:
                        return self._reuse_create(
                            session, actor, existing, key, digest, metadata, replay=True
                        )
                raise conflict("DUPLICATE_CONTENT", "任务创建发生唯一约束竞争，请重试") from exc
        finally:
            if not adopted:
                self.storage.delete(stored.storage_key)
                if cleaned_stored is not None:
                    self.storage.delete(cleaned_stored.storage_key)

    def _clean_upload(
        self, stored: StoredImage, filename: str | None, quad: list[list[float]]
    ) -> tuple[CleanUpload, StoredImage]:
        """内存内完成四角校正，再落一份派生图；两层之间不落盘中转。"""
        image_bytes = self.storage.read_bytes(
            stored.storage_key, self.storage.max_upload_bytes
        )
        try:
            cleaned = CleaningService().clean_bytes(image_bytes, quad, clean_mode="manual")
        except CleaningError as exc:
            raise bad_request("CLEANING_INVALID", str(exc)) from exc
        cleaned_stored = self.storage.store_image(
            io.BytesIO(cleaned.png), f"cleaned-{filename or 'upload'}.png", "derived"
        )
        return cleaned, cleaned_stored

    def clean_and_recognize(self, task_id: str, actor_id: str) -> str | None:
        """后台执行 auto 清洗，并在成功后创建识别 attempt。"""
        job_id: str | None = None
        with SessionLocal() as session:
            with session.begin():
                task = session.get(RecognitionTask, task_id)
                if task is None or task.clean_status != "pending" or task.status != "UPLOADED":
                    return None
                asset = session.get(Asset, task.original_asset_id)
                root = session.scalar(
                    select(AssetVersion).where(
                        AssetVersion.task_id == task_id,
                        AssetVersion.version_no == 1,
                    )
                )
                actor = session.get(User, actor_id)
                if asset is None or root is None or actor is None:
                    task.clean_status = "failed"
                    task.last_error_code = "CLEANING_FAILED"
                    return None
                task.clean_status = "running"
                job = CleaningJob(
                    id=new_uuid(),
                    task_id=task_id,
                    profile="single",
                    mode="auto",
                    status="running",
                    method=None,
                    input_asset_id=asset.id,
                    output_asset_id=None,
                    quad_json={},
                    qc_json={},
                    locate_json={},
                    created_by=actor_id,
                )
                session.add(job)
                session.flush()
                job_id = job.id
                task.current_cleaning_job_id = job.id
                image_bytes = self.storage.read_bytes(
                    asset.storage_key, self.storage.max_upload_bytes
                )
                original_filename = asset.original_filename

        progress: list[dict[str, Any]] = []

        def on_event(event: dict[str, Any]) -> None:
            """把清洗层的真实阶段事件追加到清洗记录，供前端逐步读取。"""
            progress.append(event)
            try:
                with SessionLocal() as progress_session:
                    with progress_session.begin():
                        running_job = progress_session.get(CleaningJob, job_id)
                        if running_job is None:
                            return
                        trace = dict(running_job.trace_json or {})
                        trace["progress"] = list(progress)
                        trace["schema_version"] = trace.get("schema_version") or "clean.trace.v1"
                        running_job.trace_json = trace
            except Exception as exc:  # noqa: BLE001
                logger.debug("清洗进度写入失败: %s", exc)

        try:
            cleaned = CleaningService().clean_bytes(
                image_bytes,
                clean_mode="auto",
                refine=True,
                task_id=task_id,
                on_event=on_event,
            )
            if cleaned.trace is not None:
                cleaned.trace["progress"] = list(progress)
            else:
                cleaned.trace = {"schema_version": "clean.trace.v1", "progress": list(progress)}
        except CleaningNeedsVlm as exc:
            self.fail_auto_clean(
                task_id, actor_id, "needs_review", "CLEANING_VLM_UNAVAILABLE", str(exc)
            )
            return None
        except CleaningError as exc:
            self.fail_auto_clean(
                task_id, actor_id, "failed", "CLEANING_FAILED", str(exc)
            )
            return None
        except Exception as exc:  # noqa: BLE001
            logger.exception("自动清洗失败: %s", exc)
            self.fail_auto_clean(
                task_id, actor_id, "failed", "INTERNAL_ERROR", str(exc)
            )
            return None

        cleaned_stored = self.storage.store_image(
            io.BytesIO(cleaned.png),
            f"cleaned-{original_filename or 'upload'}.png",
            "derived",
        )
        try:
            with SessionLocal() as session:
                with session.begin():
                    task = session.get(RecognitionTask, task_id)
                    if task is None or task.status in {"CANCELLED", "ARCHIVED"}:
                        self.storage.delete(cleaned_stored.storage_key)
                        return None
                    if task.clean_status not in {"running", "pending"}:
                        self.storage.delete(cleaned_stored.storage_key)
                        return None
                    asset = session.get(Asset, task.original_asset_id)
                    root = session.scalar(
                        select(AssetVersion).where(
                            AssetVersion.task_id == task_id,
                            AssetVersion.version_no == 1,
                        )
                    )
                    actor = session.get(User, actor_id)
                    if asset is None or root is None or actor is None:
                        self.storage.delete(cleaned_stored.storage_key)
                        task.clean_status = "failed"
                        task.last_error_code = "CLEANING_FAILED"
                        return None
                    version = self._insert_cleaned_version(
                        session,
                        actor,
                        task,
                        asset,
                        root,
                        cleaned,
                        cleaned_stored,
                        cleaning_job_id=job_id,
                    )
                    task.current_asset_version_id = version.id
                    task.clean_status = "succeeded"
                    published = _published_model_and_config(session)
                    if published is None:
                        task.status = "FAILED"
                        task.last_error_code = "MODEL_NOT_PUBLISHED"
                        session.flush()
                        return None
                    model, config = published
                    task.status = "RECOGNIZING"
                    task.lock_version = 1
                    attempt = _insert_attempt(
                        session,
                        task,
                        actor,
                        "initial",
                        None,
                        version,
                        model,
                        config,
                        expected_task_lock_version=1,
                        revision_return_status=None,
                        cleaning=cleaned.summary,
                    )
                    self._record_action(
                        session,
                        actor,
                        task,
                        "clean",
                        "UPLOADED",
                        "RECOGNIZING",
                        0,
                        1,
                        None,
                        {"clean_mode": "auto", "method": cleaned.method},
                        version,
                        attempt,
                    )
                    return attempt.id
        except Exception as exc:  # noqa: BLE001
            logger.exception("自动清洗落库失败: %s", exc)
            self.storage.delete(cleaned_stored.storage_key)
            self.fail_auto_clean(
                task_id, actor_id, "failed", "INTERNAL_ERROR", str(exc)
            )
            return None

    def fail_auto_clean(
        self, task_id: str, actor_id: str, status: str, code: str, message: str
    ) -> None:
        """记录 auto 清洗失败状态，任务保持可重试/人工四角。"""

        with SessionLocal() as session:
            with session.begin():
                task = session.get(RecognitionTask, task_id)
                if task is None:
                    return
                task.clean_status = status
                if status == "failed":
                    task.last_error_code = code
                job = session.scalar(
                    select(CleaningJob)
                    .where(CleaningJob.task_id == task_id)
                    .order_by(CleaningJob.created_at.desc())
                )
                if job is not None:
                    job.status = status if status in {"needs_review", "failed"} else "failed"
                    job.error_code = code
                    job.finished_at = utc_now()
                actor = session.get(User, actor_id)
                if actor is not None:
                    self.audit.record(
                        session,
                        actor,
                        "tasks.clean.failed",
                        "task",
                        task.id,
                        result="failure",
                        error_code=code,
                        details={
                            "message": message,
                            "clean_mode": task.clean_mode,
                            "clean_status": status,
                        },
                    )

    def _reuse_create(
        self,
        session: Session,
        actor: User,
        task: RecognitionTask,
        key: str,
        digest: str,
        metadata: dict[str, Any] | None,
        replay: bool,
    ) -> CreateTaskResult:
        if replay and task.request_hash != digest:
            raise conflict("IDEMPOTENCY_PAYLOAD_CONFLICT", "同一幂等键对应了不同请求内容")
        applied = True if replay else task.request_hash == digest
        data = task_dict(session, task, detail=True)
        data.update(
            {
                "deduplicated": not replay,
                "duplicate_of_task_id": task.id if not replay else None,
                "requested_payload_applied": applied,
            }
        )
        self.audit.record(
            session,
            actor,
            "tasks.create.replay" if replay else "tasks.create.deduplicate",
            "task",
            task.id,
            details={
                "idempotency_key": key,
                "requested_payload_applied": applied,
                "client_metadata": metadata,
            },
        )
        return CreateTaskResult(data, 200, replay=replay)

    def _create_new(
        self,
        session: Session,
        actor: User,
        stored: StoredImage,
        key: str,
        digest: str,
        payload: dict[str, Any],
        metadata: dict[str, Any] | None,
        description: str | None = None,
        *,
        cleaned: CleanUpload | None = None,
        cleaned_stored: StoredImage | None = None,
        clean_mode: str = "manual",
    ) -> CreateTaskResult:
        asset = Asset(
            id=new_uuid(),
            uploader_user_id=actor.id,
            storage_key=stored.storage_key,
            original_filename=stored.original_filename,
            media_type=stored.media_type,
            detected_format=stored.detected_format,
            byte_size=stored.byte_size,
            width=stored.width,
            height=stored.height,
            channels=stored.channels,
            color_mode=stored.color_mode,
            has_alpha=stored.has_alpha,
            sha256=stored.sha256,
            kind="original",
            metadata_json=copy.deepcopy(stored.metadata),
        )
        task = RecognitionTask(
            id=new_uuid(),
            owner_user_id=actor.id,
            original_asset_id=asset.id,
            status="UPLOADED",
            clean_mode=clean_mode,
            clean_status=(
                "pending" if clean_mode == "auto" else "succeeded" if clean_mode == "manual" else "skipped"
            ),
            idempotency_key=key,
            request_hash=digest,
            content_sha256=stored.sha256,
            intake_description=description,
            request_id=_request_id(),
        )
        session.add_all([asset, task])
        session.flush()

        root = AssetVersion(
            id=new_uuid(),
            task_id=task.id,
            parent_version_id=None,
            version_no=1,
            base_asset_id=asset.id,
            derived_asset_id=None,
            operation_chain_json=[],
            content_sha256=stored.sha256,
            created_by=actor.id,
            creation_reason="original",
        )
        root.root_version_id = root.id
        session.add(root)
        session.flush()

        current_version = root
        if cleaned is not None and cleaned_stored is not None:
            current_version = self._insert_cleaned_version(
                session, actor, task, asset, root, cleaned, cleaned_stored
            )

        task.current_asset_version_id = current_version.id
        session.flush()

        published = _published_model_and_config(session)
        if published is None:
            task.status = "FAILED"
            task.clean_status = "failed"
            task.last_error_code = "MODEL_NOT_PUBLISHED"
            session.flush()
            self._record_action(
                session,
                actor,
                task,
                "create",
                "UPLOADED",
                "FAILED",
                0,
                0,
                key,
                {**payload, "error_code": "MODEL_NOT_PUBLISHED"},
                current_version,
                None,
                result="failure",
                error_code="MODEL_NOT_PUBLISHED",
            )
            return CreateTaskResult(_create_data(session, task), 201)

        if clean_mode == "auto":
            task.status = "UPLOADED"
            task.lock_version = 0
            session.flush()
            self._record_action(
                session,
                actor,
                task,
                "create",
                None,
                "UPLOADED",
                None,
                0,
                key,
                {**payload, "clean_mode": "auto"},
                current_version,
                None,
            )
            return CreateTaskResult(_create_data(session, task), 201)

        model, config = published
        task.status = "RECOGNIZING"
        task.lock_version = 1
        attempt = _insert_attempt(
            session,
            task,
            actor,
            "initial",
            None,
            current_version,
            model,
            config,
            expected_task_lock_version=1,
            revision_return_status=None,
            cleaning=cleaned.summary if cleaned is not None else None,
        )
        self._record_action(
            session,
            actor,
            task,
            "create",
            "UPLOADED",
            "RECOGNIZING",
            0,
            1,
            key,
            {**payload, "client_metadata": metadata},
            current_version,
            attempt,
        )
        data = _attempt_response(session, task, attempt)
        data.update(
            {
                "deduplicated": False,
                "duplicate_of_task_id": None,
                "requested_payload_applied": True,
            }
        )
        return CreateTaskResult(data, 201, attempt_id=attempt.id)

    def _insert_cleaned_version(
        self,
        session: Session,
        actor: User,
        task: RecognitionTask,
        asset: Asset,
        root: AssetVersion,
        cleaned: CleanUpload,
        cleaned_stored: StoredImage,
        *,
        cleaning_job_id: str | None = None,
    ) -> AssetVersion:
        """把清洗成品登记为根版本的派生版本，识别即以此为输入。"""
        derived_asset = AssetService().create_image(session, actor, cleaned_stored, "derived")
        job = session.get(CleaningJob, cleaning_job_id) if cleaning_job_id else None
        if job is None:
            job = CleaningJob(
                id=new_uuid(),
                task_id=task.id,
                profile="single",
                mode="manual",
                status="succeeded",
                method=cleaned.method,
                input_asset_id=asset.id,
                output_asset_id=derived_asset.id,
                quad_json={},
                qc_json={},
                locate_json=cleaned.locate or {},
                trace_json=cleaned.trace or {},
                created_by=actor.id,
            )
            session.add(job)
        job.status = "succeeded"
        job.method = cleaned.method
        job.output_asset_id = derived_asset.id
        job.quad_json = {
            "requested": cleaned.operation.get("requested_quad"),
            "final": cleaned.summary.get("quad"),
        }
        job.qc_json = {
            key: cleaned.summary.get(key)
            for key in (
                "mode",
                "aspect",
                "border_residue_mean",
                "edge_support_mean",
                "framing_complete",
                "missing_sides",
                "needs_review",
                "attempts",
                "refine",
                "notes",
            )
        }
        job.locate_json = cleaned.locate or {}
        job.trace_json = cleaned.trace or {}
        job.finished_at = utc_now()
        if job.duration_ms is None and job.created_at is not None:
            created = job.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=job.finished_at.tzinfo)
            job.duration_ms = int((job.finished_at - created).total_seconds() * 1000)
        task.current_cleaning_job_id = job.id
        session.flush()
        max_version = session.scalar(
            select(func.max(AssetVersion.version_no)).where(AssetVersion.task_id == task.id)
        ) or 1
        version = AssetVersion(
            id=new_uuid(),
            task_id=task.id,
            parent_version_id=task.current_asset_version_id or root.id,
            version_no=int(max_version) + 1,
            root_version_id=root.id,
            base_asset_id=asset.id,
            derived_asset_id=derived_asset.id,
            operation_chain_json=[copy.deepcopy(cleaned.operation)],
            content_sha256=cleaned_stored.sha256,
            created_by=actor.id,
            creation_reason="clean",
        )
        session.add(version)
        session.flush()
        return version


    def list_tasks(
        self,
        session: Session,
        actor: User,
        task_id: str | None,
        status: str | None,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        statement = select(RecognitionTask)
        if actor.role == "reviewer":
            statement = statement.where(RecognitionTask.assignee_user_id == actor.id)
        elif actor.role == "user":
            statement = statement.where(RecognitionTask.owner_user_id == actor.id)
        elif actor.role != "admin":
            raise forbidden()
        if task_id:
            statement = statement.where(RecognitionTask.id == task_id)
        if status:
            statement = statement.where(RecognitionTask.status == status)
        result = paginate(
            session,
            statement.order_by(RecognitionTask.created_at.desc(), RecognitionTask.id),
            page,
            page_size,
        )
        return {**result.as_dict(), "items": [task_dict(session, item) for item in result.items]}

    def get_task(self, session: Session, actor: User, task_id: str) -> dict[str, Any]:
        return task_dict(session, get_task_for_actor(session, actor, task_id), detail=True)

    def get_cleaning(self, session: Session, actor: User, task_id: str) -> dict[str, Any]:
        task = get_task_for_actor(session, actor, task_id)
        job = session.scalar(
            select(CleaningJob)
            .where(CleaningJob.task_id == task.id)
            .order_by(CleaningJob.created_at.desc())
        )
        if job is None:
            raise not_found("清洗记录")
        return cleaning_job_dict(job)

    def retry_cleaning(
        self,
        session: Session,
        actor: User,
        task_id: str,
        *,
        clean_mode: str = "auto",
    ) -> dict[str, Any]:
        """重置为待清洗状态，由 API 层重新入队；历史 CleaningJob 保留。"""
        with session.begin():
            task = get_task_for_actor(session, actor, task_id)
            if actor.role not in {"user", "admin"}:
                raise forbidden()
            if actor.role == "user" and task.owner_user_id != actor.id:
                raise forbidden()
            if clean_mode != "auto":
                raise bad_request("CLEANING_INVALID", "当前重清洗只支持 auto 模式")
            if task.status in {"RECOGNIZING", "RECOGNIZING_REVISION"}:
                raise conflict("TASK_STATE_CONFLICT", "任务正在识别，不能重清洗")
            task.status = "UPLOADED"
            task.clean_mode = "auto"
            task.clean_status = "pending"
            task.last_error_code = None
            session.flush()
            return task_dict(session, task, detail=True)

    def list_attempts(
        self,
        session: Session,
        actor: User,
        task_id: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        get_task_for_actor(session, actor, task_id)
        statement = select(RecognitionAttempt).where(RecognitionAttempt.task_id == task_id)
        result = paginate(
            session,
            statement.order_by(RecognitionAttempt.sequence_no.desc()),
            page,
            page_size,
        )
        return {
            **result.as_dict(),
            "items": [attempt_dict(session, item) for item in result.items],
        }

    def get_attempt(
        self, session: Session, actor: User, task_id: str, attempt_id: str
    ) -> dict[str, Any]:
        get_task_for_actor(session, actor, task_id)
        attempt = session.scalar(
            select(RecognitionAttempt).where(
                RecognitionAttempt.id == attempt_id,
                RecognitionAttempt.task_id == task_id,
            )
        )
        if attempt is None:
            raise not_found("识别attempt")
        return attempt_dict(session, attempt, detail=True)

    def list_versions(
        self,
        session: Session,
        actor: User,
        task_id: str,
        page: int,
        page_size: int,
    ) -> dict[str, Any]:
        get_task_for_actor(session, actor, task_id)
        statement = select(AssetVersion).where(AssetVersion.task_id == task_id)
        result = paginate(
            session, statement.order_by(AssetVersion.version_no.asc()), page, page_size
        )
        return {
            **result.as_dict(),
            "items": [version_dict(session, item) for item in result.items],
        }

    def get_version(
        self, session: Session, actor: User, task_id: str, version_id: str
    ) -> dict[str, Any]:
        get_task_for_actor(session, actor, task_id)
        version = session.scalar(
            select(AssetVersion).where(
                AssetVersion.id == version_id,
                AssetVersion.task_id == task_id,
            )
        )
        if version is None:
            raise not_found("资产版本")
        return version_dict(session, version, detail=True)

    def assign(
        self,
        session: Session,
        actor: User,
        task_id: str,
        reviewer_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {
            "task_id": task_id,
            "reviewer_id": reviewer_id,
            "expected_lock_version": expected_lock_version,
        }

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin"})
            _check_lock(task, expected_lock_version)
            _require_status(task, {"REVIEW_QUEUED", "REVIEWING"})
            reviewer = session.get(User, reviewer_id)
            if reviewer is None or reviewer.role != "reviewer" or reviewer.status != "active":
                raise bad_request("VALIDATION_ERROR", "reviewer_id必须对应启用的复核员")
            previous = task.status
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"REVIEW_QUEUED", "REVIEWING"},
                {"status": "REVIEW_QUEUED", "assignee_user_id": reviewer.id},
            )
            self._record_action(
                session,
                actor,
                task,
                "assign",
                previous,
                task.status,
                expected_lock_version,
                task.lock_version,
                key,
                payload,
            )
            return task_dict(session, task, detail=True), 200, "task", task.id

        return self._execute(session, actor, "task_assign", key, payload, handler)

    def release(
        self,
        session: Session,
        actor: User,
        task_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {"task_id": task_id, "expected_lock_version": expected_lock_version}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin", "reviewer"})
            _check_lock(task, expected_lock_version)
            _require_status(task, {"REVIEWING"})
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"REVIEWING"},
                {"status": "REVIEW_QUEUED", "assignee_user_id": None},
            )
            self._record_action(
                session,
                actor,
                task,
                "release",
                "REVIEWING",
                "REVIEW_QUEUED",
                expected_lock_version,
                task.lock_version,
                key,
                payload,
            )
            return task_dict(session, task, detail=True), 200, "task", task.id

        return self._execute(session, actor, "task_release", key, payload, handler)

    def cancel(
        self,
        session: Session,
        actor: User,
        task_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {"task_id": task_id, "expected_lock_version": expected_lock_version}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin", "user"})
            _check_lock(task, expected_lock_version)
            _require_status(task, set(_CANCELLABLE_STATUSES))
            previous = task.status
            active_ids = _active_attempt_ids(session, task.id)
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                set(_CANCELLABLE_STATUSES),
                {"status": "CANCELLED"},
            )
            now = utc_now()
            if active_ids:
                session.execute(
                    update(RecognitionAttempt)
                    .where(
                        RecognitionAttempt.id.in_(active_ids),
                        RecognitionAttempt.status.in_(_ACTIVE_ATTEMPT_STATUSES),
                    )
                    .values(
                        status="cancelled",
                        finished_at=now,
                        lease_expires_at=None,
                        running_owner=None,
                        updated_at=now,
                    )
                )
                session.expire_all()
                task = session.get(RecognitionTask, task.id)
            self._record_action(
                session,
                actor,
                task,
                "cancel",
                previous,
                "CANCELLED",
                expected_lock_version,
                task.lock_version,
                key,
                payload,
                attempt_id=active_ids[0] if active_ids else None,
            )
            return task_dict(session, task, detail=True), 200, "task", task.id

        return self._execute(session, actor, "task_cancel", key, payload, handler)

    def archive(
        self,
        session: Session,
        actor: User,
        task_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {"task_id": task_id, "expected_lock_version": expected_lock_version}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin", "user"})
            _check_lock(task, expected_lock_version)
            _require_status(task, {"COMPLETED", "CANCELLED"})
            previous = task.status
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"COMPLETED", "CANCELLED"},
                {"status": "ARCHIVED", "archived_at": utc_now()},
            )
            self._record_action(
                session,
                actor,
                task,
                "archive",
                previous,
                "ARCHIVED",
                expected_lock_version,
                task.lock_version,
                key,
                payload,
            )
            return task_dict(session, task, detail=True), 200, "task", task.id

        return self._execute(session, actor, "task_archive", key, payload, handler)

    def retry(
        self,
        session: Session,
        actor: User,
        task_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {"task_id": task_id, "expected_lock_version": expected_lock_version}

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin", "user"})
            _check_lock(task, expected_lock_version)
            _require_status(task, {"FAILED"})
            if _active_attempt_ids(session, task.id):
                raise conflict("TASK_STATE_CONFLICT", "任务已有活动识别attempt")
            failed = session.scalar(
                select(RecognitionAttempt)
                .where(
                    RecognitionAttempt.task_id == task.id,
                    RecognitionAttempt.status == "failed",
                )
                .order_by(RecognitionAttempt.sequence_no.desc())
            )
            root = _root_version(session, task.id)
            if failed is None:
                parent = None
                input_version = root
                revision = False
                revision_return_status = None
            else:
                parent = failed
                input_version = session.get(AssetVersion, failed.input_asset_version_id)
                if input_version is None or input_version.task_id != task.id:
                    raise conflict("TASK_STATE_CONFLICT", "失败attempt的输入版本无效")
                revision = _is_revision_lineage(session, failed, root.id)
                revision_return_status = _retry_return_status(session, task, failed, revision)
            published = _published_model_and_config(session)
            if published is None:
                raise conflict("MODEL_NOT_PUBLISHED", "没有可用的已发布模型与配置")
            model, config = published
            target_status = "RECOGNIZING_REVISION" if revision else "RECOGNIZING"
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"FAILED"},
                {"status": target_status, "last_error_code": None},
            )
            attempt = _insert_attempt(
                session,
                task,
                actor,
                "retry",
                parent,
                input_version,
                model,
                config,
                expected_task_lock_version=task.lock_version,
                revision_return_status=revision_return_status,
            )
            self._record_action(
                session,
                actor,
                task,
                "retry",
                "FAILED",
                target_status,
                expected_lock_version,
                task.lock_version,
                key,
                payload,
                input_version,
                attempt,
            )
            return _attempt_response(session, task, attempt), 200, "task", task.id

        return self._execute(session, actor, "task_retry", key, payload, handler)

    def reidentify(
        self,
        session: Session,
        actor: User,
        task_id: str,
        asset_version_id: str,
        parent_attempt_id: str,
        expected_lock_version: int,
        key: str,
    ) -> OperationResult:
        payload = {
            "task_id": task_id,
            "asset_version_id": asset_version_id,
            "parent_attempt_id": parent_attempt_id,
            "expected_lock_version": expected_lock_version,
        }

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            task = get_task_for_actor(session, actor, task_id)
            _require_role(actor, {"admin", "reviewer"})
            _check_lock(task, expected_lock_version)
            previous = task.status
            if previous == "COMPLETED" and actor.role != "admin":
                raise forbidden("重新打开已完成任务仅限管理员")
            _require_status(task, {"REVIEW_QUEUED", "REVIEWING", "COMPLETED"})
            input_version = session.get(AssetVersion, asset_version_id)
            parent = session.get(RecognitionAttempt, parent_attempt_id)
            if input_version is None or input_version.task_id != task.id:
                raise not_found("资产版本")
            if parent is None or parent.task_id != task.id:
                raise not_found("识别attempt")
            if _active_attempt_ids(session, task.id):
                raise conflict("TASK_STATE_CONFLICT", "任务已有活动识别attempt")
            published = _published_model_and_config(session)
            if published is None:
                raise conflict("MODEL_NOT_PUBLISHED", "没有可用的已发布模型与配置")
            model, config = published
            valid_assignee = _active_reviewer(session, task.assignee_user_id)
            revision_return_status = (
                "REVIEWING"
                if valid_assignee is not None and previous in {"REVIEWING", "COMPLETED"}
                else "REVIEW_QUEUED"
            )
            values: dict[str, Any] = {
                "status": "RECOGNIZING_REVISION",
                "last_error_code": None,
            }
            if previous == "COMPLETED":
                values.update(
                    {
                        "final_pattern_id": None,
                        "final_outcome": None,
                        "confirmed_by": None,
                        "confirmed_at": None,
                        "completed_at": None,
                    }
                )
            if task.assignee_user_id is not None and valid_assignee is None:
                values["assignee_user_id"] = None
            task = _transition_task(
                session,
                task.id,
                expected_lock_version,
                {"REVIEW_QUEUED", "REVIEWING", "COMPLETED"},
                values,
            )
            attempt = _insert_attempt(
                session,
                task,
                actor,
                "explicit_reidentify",
                parent,
                input_version,
                model,
                config,
                expected_task_lock_version=task.lock_version,
                revision_return_status=revision_return_status,
            )
            self._record_action(
                session,
                actor,
                task,
                "reidentify",
                previous,
                "RECOGNIZING_REVISION",
                expected_lock_version,
                task.lock_version,
                key,
                {**payload, "revision_return_status": revision_return_status},
                input_version,
                attempt,
            )
            return _attempt_response(session, task, attempt), 202, "task", task.id

        return self._execute(session, actor, "task_reidentify", key, payload, handler)

    def fail_active_attempt(
        self,
        session: Session,
        actor: User,
        attempt_id: str,
        error_code: str,
    ) -> None:
        with session.begin():
            attempt = session.get(RecognitionAttempt, attempt_id)
            if attempt is None or attempt.status not in _ACTIVE_ATTEMPT_STATUSES:
                return
            task = session.get(RecognitionTask, attempt.task_id)
            if task is None or task.status not in _RECOGNIZING_STATUSES:
                return
            creation = (attempt.diagnostics_json or {}).get("creation") or {}
            expected = creation.get("expected_task_lock_version")
            if not isinstance(expected, int):
                return
            previous = task.status
            now = utc_now()
            result = session.execute(
                update(RecognitionTask)
                .where(
                    RecognitionTask.id == task.id,
                    RecognitionTask.lock_version == expected,
                    RecognitionTask.status.in_(_RECOGNIZING_STATUSES),
                )
                .values(
                    status="FAILED",
                    last_error_code=error_code,
                    request_id=_request_id(),
                    lock_version=expected + 1,
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                return
            session.execute(
                update(RecognitionAttempt)
                .where(
                    RecognitionAttempt.id == attempt.id,
                    RecognitionAttempt.status.in_(_ACTIVE_ATTEMPT_STATUSES),
                )
                .values(
                    status="failed",
                    error_code=error_code,
                    request_id=_request_id(),
                    finished_at=now,
                    lease_expires_at=None,
                    running_owner=None,
                    updated_at=now,
                )
            )
            session.expire_all()
            task = session.get(RecognitionTask, task.id)
            attempt = session.get(RecognitionAttempt, attempt.id)
            self._record_action(
                session,
                actor,
                task,
                "recognition_failed",
                previous,
                "FAILED",
                expected,
                expected + 1,
                None,
                {"attempt_id": attempt.id, "error_code": error_code},
                session.get(AssetVersion, attempt.input_asset_version_id),
                attempt,
                result="failure",
                error_code=error_code,
            )

    def finalize_recognition(
        self,
        session: Session,
        actor: User,
        task_id: str,
        attempt_id: str,
        operation: str | None = None,
        key: str | None = None,
        status_code: int = 200,
    ) -> dict[str, Any]:
        session.expire_all()
        with session.begin():
            task = session.get(RecognitionTask, task_id)
            attempt = session.get(RecognitionAttempt, attempt_id)
            if task is None or attempt is None or attempt.task_id != task.id:
                raise not_found("任务")
            session.refresh(task)
            session.refresh(attempt)
            data = _attempt_response(session, task, attempt)
        if operation and key:
            self.idempotency.update_response(
                session, actor, operation, key, data, status_code
            )
        return data

    def _execute(
        self,
        session: Session,
        actor: User,
        operation: str,
        key: str,
        payload: dict[str, Any],
        handler: Callable[[], tuple[dict[str, Any], int, str | None, str | None]],
    ) -> OperationResult:
        for attempt in range(2):
            try:
                return self.idempotency.execute(session, actor, operation, key, payload, handler)
            except IntegrityError as exc:
                session.rollback()
                if attempt == 1:
                    raise conflict(
                        "TASK_STATE_CONFLICT", "任务状态或活动attempt发生并发竞争"
                    ) from exc
        raise conflict("TASK_STATE_CONFLICT", "任务操作发生并发竞争")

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
        version: AssetVersion | None = None,
        attempt: RecognitionAttempt | None = None,
        attempt_id: str | None = None,
        result: str = "success",
        error_code: str | None = None,
    ) -> None:
        session.add(
            ReviewAction(
                id=new_uuid(),
                task_id=task.id,
                attempt_id=attempt.id if attempt else attempt_id,
                asset_version_id=version.id if version else None,
                actor_user_id=actor.id,
                action_type=action_type,
                from_status=from_status,
                to_status=to_status,
                from_lock_version=from_lock_version,
                to_lock_version=to_lock_version,
                payload_json=_public_json(sanitize_audit_value(payload)),
                request_id=_request_id(),
                idempotency_key=key,
            )
        )
        self.audit.record(
            session,
            actor,
            f"tasks.{action_type}",
            "task",
            task.id,
            result=result,
            error_code=error_code,
            details=payload,
        )


def _create_data(session: Session, task: RecognitionTask) -> dict[str, Any]:
    """构造创建任务（无可用模型）时的响应数据。"""
    data = task_dict(session, task, detail=True)
    data.update(
        {
            "deduplicated": False,
            "duplicate_of_task_id": None,
            "requested_payload_applied": True,
        }
    )
    return data


def _insert_attempt(
    session: Session,
    task: RecognitionTask,
    actor: User,
    trigger_type: str,
    parent: RecognitionAttempt | None,
    input_version: AssetVersion,
    model: ModelVersion,
    config: ConfigVersion,
    expected_task_lock_version: int,
    revision_return_status: str | None,
    cleaning: dict[str, Any] | None = None,
) -> RecognitionAttempt:
    """登记一次识别 attempt，并把任务指向该 attempt。"""
    if _active_attempt_ids(session, task.id):
        raise conflict("TASK_STATE_CONFLICT", "同一任务最多允许一个活动识别attempt")
    sequence_no = (
        session.scalar(
            select(func.max(RecognitionAttempt.sequence_no)).where(
                RecognitionAttempt.task_id == task.id
            )
        )
        or 0
    ) + 1
    creation = {
        "model_version_id": model.id,
        "config_version_id": config.id,
        "model": {
            "model_version_id": model.id,
            "model_version": model.version,
            "version": model.version,
            "algorithm_name": model.algorithm_name,
            "algorithm_version": model.algorithm_version,
            "schema_version": model.schema_version,
            "artifact_manifest_hash": model.artifact_manifest_hash,
            "artifact_manifest_json": copy.deepcopy(model.artifact_manifest_json),
            "dataset_manifest_hash": model.dataset_manifest_hash,
            "dependency_manifest_json": copy.deepcopy(model.dependency_manifest_json),
            "thresholds_json": copy.deepcopy(model.thresholds_json),
            "seed_json": copy.deepcopy(model.seed_json),
            "data_origin": model.data_origin,
            "is_synthetic": model.is_synthetic,
        },
        "config": {
            "config_version_id": config.id,
            "config_version": config.version,
            "version": config.version,
            "name": config.name,
            "schema_version": config.schema_version,
            "config_json": copy.deepcopy(config.config_json),
            "config_sha256": config.sha256,
            "sha256": config.sha256,
            "status": config.status,
        },
        "input_asset_version": input_version.id,
        "input_asset_version_id": input_version.id,
        "input_sha256": input_version.content_sha256,
        "revision_return_status": revision_return_status,
        "expected_task_lock_version": expected_task_lock_version,
        "trigger_type": trigger_type,
        "parent_attempt_id": parent.id if parent else None,
        "assignee_user_id": task.assignee_user_id,
    }
    if cleaning is not None:
        creation["cleaning"] = cleaning
    attempt = RecognitionAttempt(
        id=new_uuid(),
        task_id=task.id,
        parent_attempt_id=parent.id if parent else None,
        sequence_no=sequence_no,
        trigger_type=trigger_type,
        input_asset_version_id=input_version.id,
        model_version_id=model.id,
        config_version_id=config.id,
        input_sha256=input_version.content_sha256,
        status="queued",
        requested_by=actor.id,
        quality_json={},
        diagnostics_json={"creation": creation, "warnings": []},
        request_id=_request_id(),
    )
    session.add(attempt)
    session.flush()
    task.current_attempt_id = attempt.id
    session.flush()
    return attempt


def _published_model_and_config(
    session: Session,
) -> tuple[ModelVersion, ConfigVersion] | None:
    """获取当前已发布的模型与配置组合。"""
    return session.execute(
        select(ModelVersion, ConfigVersion)
        .join(ConfigVersion, ConfigVersion.id == ModelVersion.config_version_id)
        .where(
            ModelVersion.is_current.is_(True),
            ModelVersion.status == "published",
            ConfigVersion.status == "published",
        )
    ).tuples().first()


def _request_id() -> str | None:
    """读取当前请求上下文中的请求标识。"""
    return request_id_context.get() or None