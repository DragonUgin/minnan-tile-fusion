from __future__ import annotations

import copy
import hashlib
import hmac
import json
import math
import re
from datetime import timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.security import isoformat, utc_now
from app.models import (
    Asset,
    AssetVersion,
    Candidate,
    ConfigVersion,
    ExternalReviewJob,
    ModelVersion,
    Pattern,
    RecognitionAttempt,
    RecognitionTask,
    User,
    new_uuid,
)
from app.schemas.review_v1 import (
    REVIEW_SCHEMA_VERSION,
    ReviewAccepted,
    ReviewAssetReference,
    ReviewAssetVersion,
    ReviewAttemptContext,
    ReviewCallback,
    ReviewCallbackTarget,
    ReviewCandidate,
    ReviewCapabilities,
    ReviewError,
    ReviewJob,
    ReviewModel,
    ReviewRecognition,
    ReviewRequest,
    ReviewResult,
    ReviewTaskContext,
    review_callback_hash,
    review_request_hash,
)
from app.services.audit import AuditService
from app.services.review_adapters import (
    HttpReviewAdapter,
    LocalReviewAdapter,
    review_adapter_from_settings,
)

_IDEMPOTENCY_KEY = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_REVIEW_TASK_STATUSES = ("REVIEW_QUEUED", "REVIEWING")
_TERMINAL_JOB_STATUSES = {
    "succeeded",
    "failed",
    "timed_out",
    "cancelled",
    "superseded",
}
_MAX_EVENTS = 32
_MAX_DIAGNOSTIC_BYTES = 64 * 1024
_ZERO_HASH = "0" * 64


def _schema_invalid(message: str = "外部复核数据不符合review.v1契约") -> AppError:
    return AppError(422, "EXTERNAL_REVIEW_SCHEMA_INVALID", message)


def _public_json(value: Any) -> Any:
    """递归移除存储路径、凭据和租约字段；保留安全的 credential_reference。"""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            name = str(key).casefold()
            if (
                name in {"storage_key", "absolute_path", "filesystem_path", "authorization"}
                or name.endswith("_storage_key")
                or name in {"callback_credential_hash", "lease_owner", "lease_expires_at"}
                or "token" in name
                or name in {"cookie", "secret", "password"}
            ):
                continue
            result[str(key)] = _public_json(item)
        return result
    if isinstance(value, list):
        return [_public_json(item) for item in value]
    if isinstance(value, tuple):
        return [_public_json(item) for item in value]
    return value


_SNAPSHOT_CANDIDATE_EVIDENCE_EXCLUSIONS = ("nearest_sample", "pattern_samples")


def snapshot_candidate_evidence(raw: Any) -> dict[str, Any]:
    """构造 review.v1 快照的候选证据。

    review.v1 候选字段是固定白名单，样本级展示信息只走 HTTP 普通响应，
    因此从快照 evidence 中剔除，保持既有 request_hash 结构稳定。
    """
    evidence = _public_json(copy.deepcopy(raw or {}))
    for key in _SNAPSHOT_CANDIDATE_EVIDENCE_EXCLUSIONS:
        evidence.pop(key, None)
    return evidence


def _bounded_diagnostic(value: Any) -> Any:
    safe = _public_json(value)
    try:
        encoded = json.dumps(
            safe, ensure_ascii=False, sort_keys=True, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError, RecursionError):
        return {"truncated": True}
    if len(encoded) > _MAX_DIAGNOSTIC_BYTES:
        return {"truncated": True, "original_bytes": len(encoded)}
    return safe


def _clean_error(error: ReviewError | None) -> dict[str, Any] | None:
    if error is None:
        return None
    data = error.model_dump(mode="json", exclude_none=True)
    data["details"] = _bounded_diagnostic(data.get("details") or {})
    return _public_json(data)


def _clean_result(result: ReviewResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    data = result.model_dump(mode="json", exclude_none=True)
    # 外部派生资产下载授权尚未接合，不能转发任意外部 URL。
    data.pop("artifacts", None)
    data["diagnostics"] = _bounded_diagnostic(data.get("diagnostics") or {})
    data["quality"] = _bounded_diagnostic(data.get("quality") or {})
    if data.get("error"):
        data["error"]["details"] = _bounded_diagnostic(
            data["error"].get("details") or {}
        )
    return _public_json(data)


def _validate_key(key: str) -> str:
    if not isinstance(key, str) or not _IDEMPOTENCY_KEY.fullmatch(key):
        raise bad_request(
            "VALIDATION_ERROR", "Idempotency-Key须为1至128位字母、数字或 ._:- 字符"
        )
    return key


def _task_for_actor(
    session: Session, actor: User, task_id: str, *, submit: bool = False
) -> RecognitionTask:
    task = session.get(RecognitionTask, task_id)
    if task is None:
        raise not_found("任务")
    if actor.role == "admin":
        return task
    if submit:
        allowed = actor.role == "reviewer" and task.assignee_user_id == actor.id
    else:
        allowed = (
            actor.role == "reviewer" and task.assignee_user_id == actor.id
        ) or (actor.role == "user" and task.owner_user_id == actor.id)
    if not allowed:
        raise not_found("任务")
    return task


def _job_and_task_for_actor(
    session: Session, actor: User, job_id: str
) -> tuple[ExternalReviewJob, RecognitionTask]:
    job = session.get(ExternalReviewJob, job_id)
    task = session.get(RecognitionTask, job.task_id) if job is not None else None
    if job is None or task is None:
        raise not_found("外部复核job")
    if actor.role != "admin":
        allowed = (
            actor.role == "reviewer" and task.assignee_user_id == actor.id
        ) or (actor.role == "user" and task.owner_user_id == actor.id)
        if not allowed:
            raise not_found("外部复核job")
    return job, task


def _base_url(settings: Settings) -> str:
    host = settings.host.strip()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if not host:
        raise AppError(503, "EXTERNAL_REVIEW_CONFIG_INVALID", "服务host未配置")
    if ":" in host:
        host = f"[{host}]"
    scheme = "https" if settings.cookie_secure or settings.env == "production" else "http"
    return f"{scheme}://{host}:{settings.port}"


def _submission_snapshot(job: ExternalReviewJob) -> dict[str, Any]:
    response = job.response_json or {}
    snapshot = response.get("submission") or {}
    return snapshot if isinstance(snapshot, dict) else {}


def _request_from_job(job: ExternalReviewJob) -> ReviewRequest:
    raw = (job.response_json or {}).get("request")
    if not isinstance(raw, dict):
        raise conflict("TASK_STATE_CONFLICT", "外部复核job缺少原始请求快照")
    try:
        return ReviewRequest.model_validate(raw)
    except ValidationError as exc:
        raise conflict("TASK_STATE_CONFLICT", "外部复核job请求快照无效") from exc


def _job_data(
    job: ExternalReviewJob, *, admin: bool, replay: bool | None = None
) -> dict[str, Any]:
    response = _public_json(copy.deepcopy(job.response_json or {}))
    data: dict[str, Any] = {
        "job_id": job.id,
        "id": job.id,
        "task_id": job.task_id,
        "attempt_id": job.attempt_id,
        "asset_version_id": job.asset_version_id,
        "version_id": job.asset_version_id,
        "schema_version": job.schema_version,
        "adapter_type": job.adapter_type,
        "status": job.status,
        "retry_count": job.retry_count,
        "last_error_code": job.last_error_code,
        "error": response.get("error"),
        "last_request_id": job.last_request_id,
        "request_deadline_at": isoformat(job.request_deadline_at),
        "next_retry_at": isoformat(job.next_retry_at),
        "created_at": isoformat(job.created_at),
        "updated_at": isoformat(job.updated_at),
        "result": response.get("result"),
        "unresolved": response.get("unresolved") or [],
    }
    if replay is not None:
        data["idempotent_replay"] = replay
    if admin:
        data.update(
            {
                "external_job_id": job.external_job_id,
                "idempotency_key": job.idempotency_key,
                "request_hash": job.request_hash,
                "timeout_ms": job.timeout_ms,
                "lock_version": job.lock_version,
                "response_json": response,
                "request": response.get("request"),
                "submission": response.get("submission"),
                "events": response.get("events") or [],
                "acknowledgement": response.get("acknowledgement"),
            }
        )
    return data


class ExternalReviewJobService:
    def __init__(
        self,
        settings: Settings,
        audit: AuditService,
        adapter: LocalReviewAdapter | HttpReviewAdapter | Any | None = None,
    ) -> None:
        self.settings = settings
        self.audit = audit
        self.adapter = adapter or review_adapter_from_settings(settings)

    @property
    def _adapter_type(self) -> str:
        return "http" if self.settings.http_review_enabled else "local"

    async def submit(
        self, session: Session, actor: User, task_id: str, idempotency_key: str
    ) -> dict[str, Any]:
        key = _validate_key(idempotency_key)
        actor_id = actor.id
        actor_role = actor.role
        adapter_type = self._adapter_type
        try:
            with session.begin():
                task = _task_for_actor(session, actor, task_id, submit=True)
                existing = session.scalar(
                    select(ExternalReviewJob).where(
                        ExternalReviewJob.adapter_type == adapter_type,
                        ExternalReviewJob.idempotency_key == key,
                    )
                )
                if existing is not None:
                    if existing.task_id != task.id:
                        raise conflict(
                            "IDEMPOTENCY_PAYLOAD_CONFLICT",
                            "同一幂等键对应了不同外部复核请求",
                        )
                    return _job_data(
                        existing, admin=actor_role == "admin", replay=True
                    )
                if task.status not in _REVIEW_TASK_STATUSES:
                    raise conflict(
                        "TASK_STATE_CONFLICT",
                        "任务当前状态不允许提交外部复核",
                        {"current_status": task.status},
                    )
                job, request = self._create_submission(
                    session, task, key, adapter_type
                )
                session.add(job)
                session.flush()
                self.audit.record(
                    session,
                    actor,
                    "external_reviews.submit",
                    "external_review_job",
                    job.id,
                    details={
                        "job_id": job.id,
                        "task_id": task.id,
                        "attempt_id": job.attempt_id,
                        "asset_version_id": job.asset_version_id,
                        "adapter_type": adapter_type,
                        "request_hash": job.request_hash,
                    },
                )
        except IntegrityError as exc:
            session.rollback()
            with session.begin():
                task = _task_for_actor(session, actor, task_id, submit=True)
                existing = session.scalar(
                    select(ExternalReviewJob).where(
                        ExternalReviewJob.adapter_type == adapter_type,
                        ExternalReviewJob.idempotency_key == key,
                    )
                )
                if existing is not None and existing.task_id == task.id:
                    return _job_data(
                        existing, admin=actor_role == "admin", replay=True
                    )
            raise conflict(
                "IDEMPOTENCY_PAYLOAD_CONFLICT", "外部复核幂等键发生唯一约束竞争"
            ) from exc

        try:
            accepted = await self.adapter.submit(request)
            self._validate_accepted(accepted, request)
        except Exception as exc:
            self._record_submit_exception(session, actor_id, job.id, exc)
            raise
        return self._finish_submit(
            session, actor_id, actor_role, job.id, accepted
        )

    def _create_submission(
        self,
        session: Session,
        task: RecognitionTask,
        key: str,
        adapter_type: str,
    ) -> tuple[ExternalReviewJob, ReviewRequest]:
        attempt = (
            session.get(RecognitionAttempt, task.current_attempt_id)
            if task.current_attempt_id
            else None
        )
        version = (
            session.get(AssetVersion, task.current_asset_version_id)
            if task.current_asset_version_id
            else None
        )
        if (
            attempt is None
            or attempt.task_id != task.id
            or attempt.status != "succeeded"
            or version is None
            or version.task_id != task.id
            or attempt.input_asset_version_id != version.id
        ):
            raise conflict(
                "TASK_STATE_CONFLICT", "任务缺少当前成功attempt与匹配的当前资产版本"
            )
        original = session.get(Asset, task.original_asset_id)
        current = session.get(Asset, version.derived_asset_id or version.base_asset_id)
        if original is None or current is None:
            raise conflict("TASK_STATE_CONFLICT", "任务资产引用不完整")

        job_id = new_uuid()
        request_id = new_uuid()
        submitted_at = utc_now()
        timeout_ms = self.settings.http_review_total_timeout_ms
        deadline_at = submitted_at + timedelta(milliseconds=timeout_ms)
        base_url = _base_url(self.settings) if adapter_type == "http" else None
        assets = [
            self._asset_reference(original, "original", job_id, base_url),
            self._asset_reference(current, "current", job_id, base_url),
        ]
        model, threshold_version = self._model_snapshot(session, attempt)
        recognition = self._recognition_snapshot(
            session, attempt, model, threshold_version
        )
        callback = None
        unresolved: list[dict[str, Any]] = []
        if base_url is not None:
            callback = ReviewCallbackTarget(
                callback_url=(
                    f"{base_url}/api/v1/integrations/review-jobs/{job_id}/callback"
                ),
                credential_reference=f"external-review-job/{job_id}/callback",
                signature_versions=["bearer-sha256"],
            )
            unresolved = [
                {
                    "code": "ASSET_DOWNLOAD_AUTHORIZATION_PENDING",
                    "message": "资产下载专用授权待主 Agent 接合；受控引用不代表已授权匿名下载",
                    "job_id": job_id,
                    "asset_id": asset.id,
                }
                for asset in (original, current)
            ]
        try:
            request = ReviewRequest(
                schema_version=REVIEW_SCHEMA_VERSION,
                job=ReviewJob(
                    job_id=job_id,
                    request_id=request_id,
                    idempotency_key=key,
                    request_hash=_ZERO_HASH,
                    submitted_at=submitted_at,
                    deadline_at=deadline_at,
                    attempt_number=0,
                ),
                task=ReviewTaskContext(
                    task_id=task.id,
                    status_snapshot=task.status,
                    lock_version=task.lock_version,
                    priority=task.priority,
                ),
                attempt=ReviewAttemptContext(
                    attempt_id=attempt.id,
                    parent_attempt_id=attempt.parent_attempt_id,
                    sequence_no=attempt.sequence_no,
                    trigger_type=attempt.trigger_type,
                ),
                asset_version=ReviewAssetVersion(
                    version_id=version.id,
                    parent_version_id=version.parent_version_id,
                    content_sha256=version.content_sha256,
                    operation_chain=version.operation_chain_json or [],
                ),
                assets=assets,
                recognition=recognition,
                model=model,
                capabilities=ReviewCapabilities(),
                callback=callback,
            )
            digest = review_request_hash(request)
            request = request.model_copy(
                update={"job": request.job.model_copy(update={"request_hash": digest})}
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise _schema_invalid("当前识别快照不能构成有效的review.v1请求") from exc

        response_json: dict[str, Any] = {
            "request": request.model_dump(mode="json", exclude_none=True),
            "submission": {
                "task_id": task.id,
                "attempt_id": attempt.id,
                "asset_version_id": version.id,
                "task_lock_version": task.lock_version,
                "request_id": request_id,
            },
        }
        if unresolved:
            response_json["unresolved"] = unresolved
        job = ExternalReviewJob(
            id=job_id,
            task_id=task.id,
            attempt_id=attempt.id,
            asset_version_id=version.id,
            schema_version=REVIEW_SCHEMA_VERSION,
            adapter_type=adapter_type,
            external_job_id=None,
            idempotency_key=key,
            request_hash=digest,
            status="pending",
            timeout_ms=timeout_ms,
            retry_count=0,
            next_retry_at=None,
            request_deadline_at=deadline_at,
            callback_credential_hash=None,
            last_error_code=None,
            last_request_id=request_id,
            response_json=response_json,
            lease_owner=None,
            lease_expires_at=None,
            lock_version=task.lock_version,
        )
        return job, request

    @staticmethod
    def _asset_reference(
        asset: Asset, role: str, job_id: str, base_url: str | None
    ) -> ReviewAssetReference:
        download_url = None
        if base_url is not None:
            download_url = (
                f"{base_url}/api/v1/assets/{asset.id}/content"
                f"?external_review_job_id={job_id}"
            )
        try:
            return ReviewAssetReference(
                asset_id=asset.id,
                role=role,
                sha256=asset.sha256,
                byte_size=asset.byte_size,
                media_type=asset.media_type,
                width=asset.width,
                height=asset.height,
                download_url=download_url,
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise _schema_invalid("任务资产元数据不满足review.v1要求") from exc

    @staticmethod
    def _model_snapshot(
        session: Session, attempt: RecognitionAttempt
    ) -> tuple[ReviewModel, str]:
        creation = (attempt.diagnostics_json or {}).get("creation") or {}
        model_data = copy.deepcopy(creation.get("model") or {})
        config_data = copy.deepcopy(creation.get("config") or {})
        model_record = session.get(ModelVersion, attempt.model_version_id)
        config_record = session.get(ConfigVersion, attempt.config_version_id)
        if not model_data and model_record is not None:
            model_data = {
                "model_version": model_record.version,
                "artifact_manifest_hash": model_record.artifact_manifest_hash,
                "thresholds_json": copy.deepcopy(model_record.thresholds_json or {}),
                "data_origin": model_record.data_origin,
            }
        if not config_data and config_record is not None:
            config_data = {
                "config_version": config_record.version,
                "config_json": copy.deepcopy(config_record.config_json or {}),
                "config_sha256": config_record.sha256,
            }
        model_version = model_data.get("model_version") or model_data.get("version")
        config_version = config_data.get("config_version") or config_data.get("version")
        data_origin = model_data.get("data_origin")
        if not model_version or not config_version or not data_origin:
            raise _schema_invalid("识别attempt缺少完整冻结模型快照")
        thresholds = model_data.get("thresholds_json") or {}
        config_snapshot = config_data.get("config_json") or {}
        threshold_version = None
        for source in (thresholds, config_snapshot, config_data):
            if not isinstance(source, dict):
                continue
            for name in ("threshold_version", "version"):
                value = source.get(name)
                if isinstance(value, (str, int, float)) and str(value).strip():
                    threshold_version = str(value).strip()
                    break
            if threshold_version:
                break
        if not threshold_version:
            canonical = json.dumps(
                thresholds, ensure_ascii=False, sort_keys=True, separators=(",", ":")
            ).encode("utf-8")
            threshold_version = (
                f"sha256:{hashlib.sha256(canonical).hexdigest()[:16]}"
                if thresholds
                else str(config_version)
            )
        try:
            model = ReviewModel(
                model_version=str(model_version),
                config_version=str(config_version),
                artifact_manifest_hash=model_data.get("artifact_manifest_hash"),
                data_origin=data_origin,
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise _schema_invalid("识别attempt模型快照无效") from exc
        return model, threshold_version[:64]

    @staticmethod
    def _recognition_snapshot(
        session: Session,
        attempt: RecognitionAttempt,
        model: ReviewModel,
        threshold_version: str,
    ) -> ReviewRecognition:
        candidates: list[ReviewCandidate] = []
        rows = session.execute(
            select(Candidate, Pattern)
            .join(Pattern, Pattern.id == Candidate.pattern_id)
            .where(Candidate.attempt_id == attempt.id)
            .order_by(Candidate.rank.asc())
            .limit(32)
        ).all()
        for candidate, pattern in rows:
            distance = candidate.distance
            squared = candidate.distance_squared
            if distance is None and squared is not None and squared >= 0:
                distance = math.sqrt(squared)
            if squared is None and distance is not None:
                squared = distance * distance
            if (
                distance is None
                or squared is None
                or not math.isfinite(distance)
                or not math.isfinite(squared)
                or distance < 0
                or squared < 0
            ):
                raise _schema_invalid("当前识别候选缺少有效距离")
            evidence = snapshot_candidate_evidence(candidate.evidence_json or {})
            candidates.append(
                ReviewCandidate(
                    pattern_id=candidate.pattern_id,
                    code=pattern.code,
                    name=pattern.name,
                    rank=candidate.rank,
                    distance=distance,
                    distance_squared=squared,
                    margin=candidate.margin,
                    similarity_score=candidate.similarity_score,
                    gate_passed=candidate.gate_passed,
                    model_version=model.model_version,
                    config_version=model.config_version,
                    threshold_version=threshold_version,
                    evidence=evidence,
                )
            )
        quality = _public_json(copy.deepcopy(attempt.quality_json or {}))
        diagnostics = _public_json(copy.deepcopy(attempt.diagnostics_json or {}))
        diagnostics.pop("creation", None)
        warnings = diagnostics.get("warnings") or quality.get("warnings") or []
        try:
            return ReviewRecognition(
                candidates=candidates,
                quality=quality,
                warnings=warnings,
                diagnostics=diagnostics,
            )
        except (ValidationError, TypeError, ValueError) as exc:
            raise _schema_invalid("当前识别质量、警告或诊断快照无效") from exc

    @staticmethod
    def _validate_accepted(accepted: ReviewAccepted, request: ReviewRequest) -> None:
        expected = request.job
        if (
            str(accepted.job_id) != str(expected.job_id)
            or str(accepted.request_id) != str(expected.request_id)
            or accepted.idempotency_key != expected.idempotency_key
            or accepted.request_hash != expected.request_hash
        ):
            raise _schema_invalid("外部复核ACK的job/request/idempotency/hash谱系不匹配")
        result = accepted.result
        if result is not None:
            if (
                str(result.job_id) != str(expected.job_id)
                or str(result.request_id) != str(expected.request_id)
                or result.idempotency_key != expected.idempotency_key
                or result.request_hash != expected.request_hash
                or str(result.task_id) != str(request.task.task_id)
                or str(result.attempt_id) != str(request.attempt.attempt_id)
                or result.status != accepted.status
            ):
                raise _schema_invalid("外部复核ACK结果谱系或状态不匹配")

    def _record_submit_exception(
        self, session: Session, actor_id: str, job_id: str, exc: Exception
    ) -> None:
        code = exc.code if isinstance(exc, AppError) else "INTERNAL_ERROR"
        status = "timed_out" if code == "EXTERNAL_REVIEW_TIMEOUT" else "failed"
        with session.begin():
            job = session.get(ExternalReviewJob, job_id)
            if job is None:
                return
            actor = session.get(User, actor_id)
            response = copy.deepcopy(job.response_json or {})
            response["error"] = {
                "code": code,
                "message": exc.message if isinstance(exc, AppError) else "外部复核提交失败",
            }
            job.response_json = response
            job.status = status
            job.last_error_code = code
            self.audit.record(
                session,
                actor,
                "external_reviews.submit_failed",
                "external_review_job",
                job.id,
                result="failure",
                error_code=code,
                details={"job_id": job.id, "task_id": job.task_id},
            )

    def _finish_submit(
        self,
        session: Session,
        actor_id: str,
        actor_role: str,
        job_id: str,
        accepted: ReviewAccepted,
    ) -> dict[str, Any]:
        with session.begin():
            job = session.get(ExternalReviewJob, job_id)
            if job is None:
                raise not_found("外部复核job")
            task = session.get(RecognitionTask, job.task_id)
            actor = session.get(User, actor_id)
            if task is None:
                raise not_found("外部复核job")
            response = copy.deepcopy(job.response_json or {})
            if job.status in _TERMINAL_JOB_STATUSES:
                self.audit.record(
                    session,
                    actor,
                    "external_reviews.submit_duplicate",
                    "external_review_job",
                    job.id,
                    details={"job_id": job.id, "status": job.status},
                )
                return _job_data(job, admin=actor_role == "admin", replay=True)
            if not self._is_fresh(job, task, response):
                self._mark_superseded(job, response, "submission_context_changed")
                self.audit.record(
                    session,
                    actor,
                    "external_reviews.submit_late",
                    "external_review_job",
                    job.id,
                    details={"job_id": job.id, "task_id": task.id},
                )
                return _job_data(job, admin=actor_role == "admin", replay=False)

            if accepted.status == "succeeded":
                target_status = self._review_task_status(session, task)
                result = session.execute(
                    update(RecognitionTask)
                    .where(
                        RecognitionTask.id == task.id,
                        RecognitionTask.current_attempt_id == job.attempt_id,
                        RecognitionTask.current_asset_version_id == job.asset_version_id,
                        RecognitionTask.lock_version == job.lock_version,
                        RecognitionTask.status.in_(_REVIEW_TASK_STATUSES),
                    )
                    .values(status=target_status, updated_at=utc_now())
                )
                if result.rowcount != 1:
                    self._mark_superseded(job, response, "submission_update_conflict")
                    self.audit.record(
                        session,
                        actor,
                        "external_reviews.submit_late",
                        "external_review_job",
                        job.id,
                        details={"job_id": job.id, "task_id": task.id},
                    )
                    return _job_data(job, admin=actor_role == "admin", replay=False)
            self._apply_accepted(job, response, accepted)
            self.audit.record(
                session,
                actor,
                "external_reviews.submit_ack",
                "external_review_job",
                job.id,
                details={"job_id": job.id, "task_id": task.id, "status": job.status},
            )
            return _job_data(job, admin=actor_role == "admin", replay=False)

    @staticmethod
    def _is_fresh(
        job: ExternalReviewJob, task: RecognitionTask, response: dict[str, Any]
    ) -> bool:
        snapshot = response.get("submission") or {}
        return (
            job.status not in {"cancelled", "superseded"}
            and task.status in _REVIEW_TASK_STATUSES
            and task.current_attempt_id == job.attempt_id
            and task.current_asset_version_id == job.asset_version_id
            and snapshot.get("task_id") == task.id
            and snapshot.get("attempt_id") == job.attempt_id
            and snapshot.get("asset_version_id") == job.asset_version_id
            and snapshot.get("task_lock_version") == task.lock_version
            and job.lock_version == task.lock_version
        )

    @staticmethod
    def _review_task_status(session: Session, task: RecognitionTask) -> str:
        reviewer = (
            session.get(User, task.assignee_user_id) if task.assignee_user_id else None
        )
        if (
            reviewer is not None
            and reviewer.role == "reviewer"
            and reviewer.status == "active"
        ):
            return "REVIEWING"
        return "REVIEW_QUEUED"

    @staticmethod
    def _mark_superseded(
        job: ExternalReviewJob, response: dict[str, Any], reason: str
    ) -> None:
        job.status = "superseded"
        job.last_error_code = "EXTERNAL_REVIEW_SUPERSEDED"
        response.pop("result", None)
        response["late"] = {"reason": reason, "received_at": isoformat(utc_now())}
        job.response_json = response

    @staticmethod
    def _apply_accepted(
        job: ExternalReviewJob, response: dict[str, Any], accepted: ReviewAccepted
    ) -> None:
        job.status = accepted.status
        job.external_job_id = str(accepted.job_id)
        job.last_request_id = str(accepted.request_id)
        job.next_retry_at = None
        response["acknowledgement"] = {
            "schema_version": accepted.schema_version,
            "job_id": str(accepted.job_id),
            "request_id": str(accepted.request_id),
            "idempotency_key": accepted.idempotency_key,
            "request_hash": accepted.request_hash,
            "status": accepted.status,
            "accepted_at": isoformat(accepted.accepted_at),
        }
        result = _clean_result(accepted.result)
        if result is not None:
            response["result"] = result
        error = _clean_error(accepted.result.error if accepted.result else None)
        if error is not None:
            response["error"] = error
        if accepted.status in {"succeeded", "pending", "submitted", "running"}:
            job.last_error_code = None
            response.pop("error", None)
        elif accepted.result and accepted.result.error:
            job.last_error_code = accepted.result.error.code
        elif accepted.status == "timed_out":
            job.last_error_code = "EXTERNAL_REVIEW_TIMEOUT"
        elif accepted.status == "cancelled":
            job.last_error_code = "REVIEW_CANCELLED"
        elif accepted.status == "failed":
            job.last_error_code = "EXTERNAL_REVIEW_FAILED"
        job.response_json = response

    def get(self, session: Session, actor: User, job_id: str) -> dict[str, Any]:
        with session.begin():
            job, _ = _job_and_task_for_actor(session, actor, job_id)
            return _job_data(job, admin=actor.role == "admin")

    async def cancel(
        self,
        session: Session,
        actor: User,
        job_id: str,
        expected_lock_version: int,
    ) -> dict[str, Any]:
        actor_id = actor.id
        actor_role = actor.role
        with session.begin():
            if actor_role != "admin":
                raise not_found("外部复核job")
            job, task = _job_and_task_for_actor(session, actor, job_id)
            if task.lock_version != expected_lock_version:
                raise conflict(
                    "LOCK_VERSION_CONFLICT",
                    "任务锁版本已变化",
                    {
                        "expected_lock_version": expected_lock_version,
                        "current_lock_version": task.lock_version,
                    },
                )
            if job.status in {"cancelled", "superseded"}:
                return _job_data(job, admin=True)
            request = _request_from_job(job)
            self.audit.record(
                session,
                actor,
                "external_reviews.cancel",
                "external_review_job",
                job.id,
                details={
                    "job_id": job.id,
                    "task_id": task.id,
                    "expected_lock_version": expected_lock_version,
                },
            )
        try:
            accepted = await self.adapter.cancel(request, expected_lock_version)
            self._validate_accepted(accepted, request)
        except Exception as exc:
            self._record_cancel_exception(session, actor_id, job_id, exc)
            raise
        return self._finish_cancel(session, actor_id, job_id, accepted)

    def _record_cancel_exception(
        self, session: Session, actor_id: str, job_id: str, exc: Exception
    ) -> None:
        code = exc.code if isinstance(exc, AppError) else "INTERNAL_ERROR"
        with session.begin():
            job = session.get(ExternalReviewJob, job_id)
            if job is None:
                return
            response = copy.deepcopy(job.response_json or {})
            response["cancel_error"] = {"code": code}
            job.response_json = response
            job.last_error_code = code
            self.audit.record(
                session,
                session.get(User, actor_id),
                "external_reviews.cancel_failed",
                "external_review_job",
                job.id,
                result="failure",
                error_code=code,
                details={"job_id": job.id, "task_id": job.task_id},
            )

    def _finish_cancel(
        self,
        session: Session,
        actor_id: str,
        job_id: str,
        accepted: ReviewAccepted,
    ) -> dict[str, Any]:
        with session.begin():
            job = session.get(ExternalReviewJob, job_id)
            if job is None:
                raise not_found("外部复核job")
            response = copy.deepcopy(job.response_json or {})
            previous = job.status
            self._apply_accepted(job, response, accepted)
            # 本地同步完成的 job 取消仍返回 succeeded，不能倒写成 cancelled。
            if previous == "succeeded" or accepted.status == "succeeded":
                job.status = "succeeded"
                job.last_error_code = None
            if previous == "superseded":
                job.status = "superseded"
            self.audit.record(
                session,
                session.get(User, actor_id),
                "external_reviews.cancel_ack",
                "external_review_job",
                job.id,
                details={
                    "job_id": job.id,
                    "task_id": job.task_id,
                    "requested_status": accepted.status,
                    "status": job.status,
                },
            )
            return _job_data(job, admin=True)

    def authenticate_callback(self, authorization: str | None) -> None:
        configured = self.settings.external_review_callback_token
        if not configured:
            raise AppError(
                503,
                "REVIEW_CALLBACK_AUTH_NOT_CONFIGURED",
                "外部复核回调鉴权未配置",
            )
        scheme, separator, presented = (
            authorization.partition(" ") if authorization else ("", "", "")
        )
        valid_format = (
            bool(separator)
            and scheme.casefold() == "bearer"
            and bool(presented)
            and presented == presented.strip()
            and not any(character.isspace() for character in presented)
        )
        expected_digest = hashlib.sha256(configured.encode("utf-8")).digest()
        presented_digest = hashlib.sha256(presented.encode("utf-8")).digest()
        if not valid_format or not hmac.compare_digest(
            expected_digest, presented_digest
        ):
            raise AppError(
                401, "REVIEW_CALLBACK_AUTH_INVALID", "外部复核回调鉴权无效"
            )

    def callback(
        self, session: Session, job_id: str, raw_body: bytes
    ) -> dict[str, Any]:
        try:
            try:
                event = ReviewCallback.model_validate_json(raw_body)
            except (ValidationError, ValueError, UnicodeError) as exc:
                raise _schema_invalid("外部复核回调JSON或schema无效") from exc
            if event.event_hash != review_callback_hash(event):
                raise _schema_invalid("外部复核回调event_hash不匹配")

            with session.begin():
                job = session.get(ExternalReviewJob, job_id)
                if job is None:
                    raise not_found("外部复核job")
                response = copy.deepcopy(job.response_json or {})
                events = response.get("events") or []
                if not isinstance(events, list):
                    events = []
                existing = next(
                    (
                        item
                        for item in events
                        if isinstance(item, dict)
                        and item.get("event_id") == str(event.event_id)
                    ),
                    None,
                )
                if existing is not None:
                    if existing.get("event_hash") != event.event_hash:
                        raise conflict(
                            "IDEMPOTENCY_PAYLOAD_CONFLICT",
                            "同一回调事件ID对应了不同内容",
                        )
                    self.audit.record(
                        session,
                        None,
                        "external_reviews.callback_duplicate",
                        "external_review_job",
                        job.id,
                        details={
                            "job_id": job.id,
                            "event_id": str(event.event_id),
                            "disposition": "duplicate",
                        },
                    )
                    return copy.deepcopy(existing["ack"])

                request = _request_from_job(job)
                self._validate_callback_lineage(job, request, event)
                task = session.get(RecognitionTask, job.task_id)
                fresh = (
                    task is not None
                    and job.status not in _TERMINAL_JOB_STATUSES
                    and self._is_fresh(job, task, response)
                )
                disposition = "accepted"
                if not fresh:
                    disposition = "late"
                elif event.status.status == "succeeded" and task is not None:
                    target_status = self._review_task_status(session, task)
                    result = session.execute(
                        update(RecognitionTask)
                        .where(
                            RecognitionTask.id == task.id,
                            RecognitionTask.current_attempt_id == job.attempt_id,
                            RecognitionTask.current_asset_version_id
                            == job.asset_version_id,
                            RecognitionTask.lock_version == job.lock_version,
                            RecognitionTask.status.in_(_REVIEW_TASK_STATUSES),
                        )
                        .values(
                            status=target_status,
                            lock_version=job.lock_version + 1,
                            updated_at=utc_now(),
                        )
                    )
                    if result.rowcount != 1:
                        disposition = "late"
                    else:
                        disposition = "applied"
                        self._apply_callback_status(job, response, event)
                elif event.status.status in {
                    "pending",
                    "submitted",
                    "running",
                    "failed",
                    "timed_out",
                    "cancelled",
                    "superseded",
                }:
                    self._apply_callback_status(job, response, event)
                    if event.status.status == "failed":
                        disposition = "applied"

                received_at = isoformat(utc_now())
                ack = {
                    "job_id": job.id,
                    "event_id": str(event.event_id),
                    "status": event.status.status,
                    "disposition": disposition,
                    "received_at": received_at,
                }
                events.append(
                    {
                        "event_id": str(event.event_id),
                        "event_hash": event.event_hash,
                        "received_at": received_at,
                        "disposition": disposition,
                        "ack": copy.deepcopy(ack),
                    }
                )
                response["events"] = events[-_MAX_EVENTS:]
                job.response_json = response
                self.audit.record(
                    session,
                    None,
                    "external_reviews.callback_late"
                    if disposition == "late"
                    else "external_reviews.callback",
                    "external_review_job",
                    job.id,
                    details={
                        "job_id": job.id,
                        "task_id": job.task_id,
                        "event_id": str(event.event_id),
                        "status": event.status.status,
                        "disposition": disposition,
                    },
                )
                return ack
        except AppError as exc:
            session.rollback()
            with session.begin():
                self.audit.record(
                    session,
                    None,
                    "external_reviews.callback_rejected",
                    "external_review_job",
                    job_id,
                    result="failure",
                    error_code=exc.code,
                    details={"job_id": job_id},
                )
            raise

    @staticmethod
    def _validate_callback_lineage(
        job: ExternalReviewJob, request: ReviewRequest, event: ReviewCallback
    ) -> None:
        status = event.status
        expected = request.job
        if (
            str(status.job_id) != job.id
            or str(status.job_id) != str(expected.job_id)
            or str(status.request_id) != str(expected.request_id)
            or status.idempotency_key != job.idempotency_key
            or status.idempotency_key != expected.idempotency_key
            or status.request_hash != job.request_hash
            or status.request_hash != expected.request_hash
            or str(status.task_id) != job.task_id
            or str(status.attempt_id) != job.attempt_id
        ):
            raise _schema_invalid("回调job/request/idempotency/hash或谱系不匹配")
        result = status.result
        if result is not None:
            if (
                str(result.job_id) != job.id
                or str(result.request_id) != str(expected.request_id)
                or result.idempotency_key != job.idempotency_key
                or result.request_hash != job.request_hash
                or str(result.task_id) != job.task_id
                or str(result.attempt_id) != job.attempt_id
                or result.status != status.status
            ):
                raise _schema_invalid("回调结果job/task/attempt/key/hash或状态不匹配")

    @staticmethod
    def _apply_callback_status(
        job: ExternalReviewJob, response: dict[str, Any], event: ReviewCallback
    ) -> None:
        status = event.status
        job.status = status.status
        job.last_request_id = str(status.request_id)
        job.updated_at = status.updated_at
        result = _clean_result(status.result)
        if result is not None:
            response["result"] = result
        error = _clean_error(status.error or (status.result.error if status.result else None))
        if error is not None:
            response["error"] = error
        if status.status in {"succeeded", "pending", "submitted", "running"}:
            job.last_error_code = None
            response.pop("error", None)
        elif error is not None:
            job.last_error_code = error.get("code")
        elif status.status == "failed":
            job.last_error_code = "EXTERNAL_REVIEW_FAILED"
        elif status.status == "timed_out":
            job.last_error_code = "EXTERNAL_REVIEW_TIMEOUT"
        elif status.status == "cancelled":
            job.last_error_code = "REVIEW_CANCELLED"