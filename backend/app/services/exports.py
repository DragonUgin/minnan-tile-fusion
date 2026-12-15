import csv
import hashlib
import io
import os
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.responses import current_request_id
from app.core.security import ensure_utc, isoformat, utc_now
from app.models import (
    Asset,
    AssetVersion,
    Candidate,
    ConfigVersion,
    ExportJob,
    ModelVersion,
    Pattern,
    RecognitionAttempt,
    RecognitionTask,
    ReviewAction,
    User,
)
from app.schemas.exports import ExportCreateRequest
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult, request_hash
from app.storage.formats import canonical_json_bytes, safe_csv_cell, safe_zip_entry_name
from app.storage.local import LocalStorage, StoredBinary

MAX_TASKS = 100
MAX_SOURCE_FILES = 1000
MAX_STRUCTURED_BYTES = 64 * 1024 * 1024
MAX_TOTAL_SOURCE_BYTES = 512 * 1024 * 1024
MAX_OUTPUT_BYTES = 600 * 1024 * 1024
EXPORT_TTL = timedelta(hours=24)
SCHEMA_VERSION = "tile-export/v1"
MANIFEST_SCHEMA_VERSION = "tile-export-manifest/v1"
MEDIA_TYPES = {
    "json": "application/json",
    "csv": "text/csv; charset=utf-8",
    "zip": "application/zip",
}
DETECTED_FORMATS = {"json": "JSON", "csv": "CSV", "zip": "ZIP"}
IMAGE_EXTENSIONS = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "TIFF": ".tiff",
    "BMP": ".bmp",
    "WEBP": ".webp",
}
CSV_COLUMNS = [
    "task_id",
    "status",
    "priority",
    "owner_user_id",
    "assignee_user_id",
    "current_asset_version_id",
    "current_attempt_id",
    "final_pattern_id",
    "final_pattern_code",
    "final_pattern_name",
    "final_outcome",
    "confirmed_by",
    "confirmed_at",
    "created_at",
    "updated_at",
    "completed_at",
    "archived_at",
    "last_error_code",
    "original_assets_json",
    "derived_assets_json",
    "attempts_json",
    "review_actions_json",
]
ERROR_MESSAGES = {
    "RESOURCE_NOT_FOUND": "导出任务不存在或当前不可见",
    "EXPORT_DATA_INVALID": "导出数据包含无法安全序列化的值",
    "EXPORT_SOURCE_TOO_LARGE": "源资产超过单文件大小限制",
    "EXPORT_FILE_LIMIT_EXCEEDED": "导出文件数量超过限制",
    "EXPORT_TOTAL_BYTES_EXCEEDED": "导出源资产累计大小超过限制",
    "EXPORT_OUTPUT_TOO_LARGE": "导出结果超过大小限制",
    "EXPORT_SOURCE_UNAVAILABLE": "受控源资产不可用或内容已变化",
    "STORAGE_INSUFFICIENT": "受控存储当前不可用",
    "EXPORT_GENERATION_FAILED": "导出生成失败",
    "EXPORT_CREATE_FAILED": "导出创建失败",
}
_PUBLIC_GENERATION_CODES = set(ERROR_MESSAGES)


@dataclass(frozen=True)
class SourceAsset:
    task_id: str
    asset_id: str
    kind: str
    storage_key: str
    extension: str
    sha256: str
    byte_size: int


@dataclass(frozen=True)
class ExportSnapshot:
    document: dict[str, Any]
    sources: list[SourceAsset]


@dataclass(frozen=True)
class ExportContent:
    path: Path
    media_type: str
    filename: str
    byte_size: int
    sha256: str


class ExportService:
    def __init__(self, storage: LocalStorage, assets: AssetService, audit: AuditService) -> None:
        self.storage = storage
        self.assets = assets
        self.audit = audit

    def create(
        self,
        session: Session,
        actor: User,
        request: ExportCreateRequest,
        idempotency_key: str,
    ) -> OperationResult:
        prepared = self._prepare_create(session, actor, request, idempotency_key)
        if isinstance(prepared, OperationResult):
            return prepared
        return self._generate(session, actor, prepared)

    def _prepare_create(
        self,
        session: Session,
        actor: User,
        request: ExportCreateRequest,
        idempotency_key: str,
    ) -> ExportJob | OperationResult:
        include = request.include.model_dump()
        requested_ids = sorted({str(task_id) for task_id in request.scope.task_ids})
        normalized = {
            "format": request.format,
            "scope": {"task_ids": requested_ids},
            "include": include,
        }
        digest = request_hash("create_export", normalized)
        try:
            IdempotencyService._validate_key(idempotency_key)
            with session.begin():
                existing = self._by_idempotency_key(session, actor, idempotency_key)
                if existing is not None:
                    return self._replay(session, actor, existing, digest)

            if len(requested_ids) > MAX_TASKS:
                raise bad_request(
                    "EXPORT_TASK_LIMIT_EXCEEDED",
                    f"单次导出最多允许{MAX_TASKS}个任务",
                )
            with session.begin():
                if requested_ids:
                    tasks = self._authorized_tasks(session, actor, requested_ids, "任务")
                    scope_type = "tasks"
                else:
                    tasks = self._all_authorized_tasks(session, actor)
                    scope_type = "all_authorized"
                snapshot = {
                    "task_ids": [task.id for task in tasks],
                    "include": include,
                }

            job = ExportJob(
                requester_user_id=actor.id,
                format=request.format,
                scope_type=scope_type,
                scope_json=snapshot,
                request_hash=digest,
                idempotency_key=idempotency_key,
                status="pending",
                request_id=current_request_id() or None,
            )
            try:
                with session.begin():
                    session.add(job)
                    session.flush()
                    self.audit.record(
                        session,
                        actor,
                        "exports.create",
                        "export_job",
                        job.id,
                        details={
                            "format": job.format,
                            "scope_type": job.scope_type,
                            "task_count": len(snapshot["task_ids"]),
                        },
                    )
            except IntegrityError:
                session.rollback()
                with session.begin():
                    existing = self._by_idempotency_key(session, actor, idempotency_key)
                    if existing is None:
                        raise AppError(
                            503, "EXPORT_CREATE_FAILED", "导出创建失败，请重试"
                        ) from None
                    return self._replay(session, actor, existing, digest)
            return job
        except AppError as exc:
            self._audit_error(
                session,
                actor,
                "exports.create",
                exc,
                details={"format": request.format},
            )
            raise
        except Exception as exc:
            public = AppError(503, "EXPORT_CREATE_FAILED", "导出创建失败，请重试")
            self._audit_error(
                session,
                actor,
                "exports.create",
                public,
                details={"format": request.format},
            )
            raise public from exc

    def _generate(self, session: Session, actor: User, job: ExportJob) -> OperationResult:
        job_id = job.id
        temporary: Path | None = None
        stored: StoredBinary | None = None
        result_committed = False
        try:
            with session.begin():
                current = session.get(ExportJob, job_id)
                if current is None or current.status != "pending":
                    raise conflict("EXPORT_NOT_READY", "导出当前状态不能生成")
                current.status = "running"

            with session.begin():
                current = session.get(ExportJob, job_id)
                if current is None:
                    raise not_found("导出")
                snapshot = self._build_snapshot(session, actor, current)

            session.rollback()
            descriptor, temporary_name = tempfile.mkstemp(
                dir=self.storage.root / "tmp",
                prefix="export-",
                suffix=f".{job.format}",
            )
            os.close(descriptor)
            temporary = Path(temporary_name)
            if job.format == "json":
                row_count, file_count, asset_count = self._write_json(temporary, snapshot)
            elif job.format == "csv":
                row_count, file_count, asset_count = self._write_csv(temporary, snapshot)
            else:
                row_count, file_count, asset_count = self._write_zip(temporary, snapshot)
            if temporary.stat().st_size > MAX_OUTPUT_BYTES:
                raise AppError(413, "EXPORT_OUTPUT_TOO_LARGE", "导出结果超过大小限制")

            filename = f"minnan-export-{job_id}.{job.format}"
            with temporary.open("rb") as stream:
                stored = self.storage.store_binary(
                    stream,
                    filename,
                    "export",
                    f".{job.format}",
                    MAX_OUTPUT_BYTES,
                )

            with session.begin():
                current = session.get(ExportJob, job_id)
                if current is None or current.status != "running":
                    raise conflict("EXPORT_NOT_READY", "导出当前状态不能完成")
                asset = self.assets.create_binary(
                    session,
                    actor,
                    stored,
                    "export",
                    MEDIA_TYPES[job.format],
                    DETECTED_FORMATS[job.format],
                    {
                        "schema_version": SCHEMA_VERSION,
                        "export_id": job_id,
                        "format": job.format,
                        "task_count": len(current.scope_json["task_ids"]),
                        "asset_count": asset_count,
                        "row_count": row_count,
                        "file_count": file_count,
                    },
                )
                now = utc_now()
                current.result_asset_id = asset.id
                current.status = "succeeded"
                current.row_count = row_count
                current.file_count = file_count
                current.byte_size = stored.byte_size
                current.error_code = None
                current.completed_at = now
                current.expires_at = now + EXPORT_TTL
                self.audit.record(
                    session,
                    actor,
                    "exports.generate",
                    "export_job",
                    job_id,
                    details={
                        "format": job.format,
                        "row_count": row_count,
                        "file_count": file_count,
                        "asset_count": asset_count,
                        "byte_size": stored.byte_size,
                    },
                )
                data = export_job_dict(current, asset)
            result_committed = True
            return OperationResult(data, 201)
        except Exception as exc:
            session.rollback()
            public = self._public_generation_error(exc)
            if stored is not None and not result_committed:
                self.storage.delete(stored.storage_key)
            try:
                with session.begin():
                    current = session.get(ExportJob, job_id)
                    if current is not None and not result_committed:
                        current.status = "failed"
                        current.result_asset_id = None
                        current.row_count = 0
                        current.file_count = 0
                        current.byte_size = 0
                        current.error_code = public.code
                        current.completed_at = utc_now()
                        current.expires_at = None
                    self.audit.record(
                        session,
                        actor,
                        "exports.generate",
                        "export_job",
                        job_id,
                        result="failure",
                        error_code=public.code,
                        details={"format": job.format},
                    )
            except Exception:
                session.rollback()
            raise public from exc
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass

    def get(self, session: Session, actor: User, export_id: str) -> dict[str, Any]:
        try:
            with session.begin():
                job = self._authorized_job(session, actor, export_id)
                self._refresh_expiration(job)
                asset = session.get(Asset, job.result_asset_id) if job.result_asset_id else None
                self.audit.record(
                    session,
                    actor,
                    "exports.get",
                    "export_job",
                    job.id,
                    details={"format": job.format, "status": job.status},
                )
                return export_job_dict(job, asset)
        except AppError as exc:
            self._audit_error(session, actor, "exports.get", exc, export_id)
            raise
        except Exception as exc:
            public = AppError(503, "EXPORT_READ_FAILED", "无法读取导出状态")
            self._audit_error(session, actor, "exports.get", public, export_id)
            raise public from exc

    def content(self, session: Session, actor: User, export_id: str) -> ExportContent:
        try:
            with session.begin():
                job = self._authorized_job(session, actor, export_id)
                self._refresh_expiration(job)
                asset = session.get(Asset, job.result_asset_id) if job.result_asset_id else None
                if (
                    job.status == "expired"
                    or (job.expires_at is not None and ensure_utc(job.expires_at) <= utc_now())
                    or (asset is not None and asset.status == "deleted")
                ):
                    raise AppError(410, "EXPORT_EXPIRED", "导出已过期或已删除")
                if job.status != "succeeded":
                    raise conflict("EXPORT_NOT_READY", "导出尚未成功完成")
                if asset is None:
                    raise AppError(410, "EXPORT_EXPIRED", "导出结果已删除或不可用")
                if asset.kind != "export" or asset.status != "active":
                    raise AppError(503, "STORAGE_INSUFFICIENT", "导出结果资产不可用")
                storage_key = asset.storage_key
                byte_size = asset.byte_size
                sha256 = asset.sha256
                export_format = job.format

            path = self.storage.path_for(storage_key)
            try:
                if not path.is_file() or path.stat().st_size != byte_size:
                    raise AppError(503, "STORAGE_INSUFFICIENT", "导出结果文件不可用")
            except FileNotFoundError as exc:
                raise AppError(503, "STORAGE_INSUFFICIENT", "导出结果文件不可用") from exc
            except OSError as exc:
                raise AppError(503, "STORAGE_INSUFFICIENT", "无法读取导出结果文件") from exc

            with session.begin():
                self.audit.record(
                    session,
                    actor,
                    "exports.content",
                    "export_job",
                    export_id,
                    details={"format": export_format, "byte_size": byte_size},
                )
            return ExportContent(
                path=path,
                media_type=MEDIA_TYPES[export_format],
                filename=f"minnan-export-{export_id}.{export_format}",
                byte_size=byte_size,
                sha256=sha256,
            )
        except AppError as exc:
            self._audit_error(session, actor, "exports.content", exc, export_id)
            raise
        except Exception as exc:
            public = AppError(503, "STORAGE_INSUFFICIENT", "导出结果文件不可用")
            self._audit_error(session, actor, "exports.content", public, export_id)
            raise public from exc

    def delete(self, session: Session, actor: User, export_id: str) -> dict[str, Any]:
        try:
            with session.begin():
                job = self._authorized_job(session, actor, export_id)
                self._refresh_expiration(job)
                asset = session.get(Asset, job.result_asset_id) if job.result_asset_id else None
                if job.status == "expired" or (
                    job.expires_at is not None and ensure_utc(job.expires_at) <= utc_now()
                ):
                    raise AppError(410, "EXPORT_EXPIRED", "导出已过期或已删除")
                if job.status == "succeeded" and (
                    asset is None or asset.status == "deleted" or asset.kind != "export"
                ):
                    raise AppError(410, "EXPORT_EXPIRED", "导出结果已删除或不可用")
                if job.status in {"pending", "running"}:
                    raise conflict("EXPORT_NOT_READY", "导出正在生成，不能删除")
                storage_key = asset.storage_key if asset is not None else None
                export_format = job.format

            if storage_key is not None:
                path = self.storage.path_for(storage_key)
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    raise AppError(503, "STORAGE_INSUFFICIENT", "无法删除导出结果文件") from exc

            with session.begin():
                job = self._authorized_job(session, actor, export_id)
                if job.status == "expired":
                    raise AppError(410, "EXPORT_EXPIRED", "导出已过期或已删除")
                asset = session.get(Asset, job.result_asset_id) if job.result_asset_id else None
                now = utc_now()
                if asset is not None:
                    if asset.kind != "export":
                        raise AppError(503, "STORAGE_INSUFFICIENT", "导出结果资产无效")
                    asset.status = "deleted"
                    asset.deleted_at = asset.deleted_at or now
                job.status = "expired"
                job.completed_at = job.completed_at or now
                job.expires_at = now
                job.error_code = None
                self.audit.record(
                    session,
                    actor,
                    "exports.delete",
                    "export_job",
                    export_id,
                    details={"format": export_format, "had_result": asset is not None},
                )
                return export_job_dict(job, asset)
        except AppError as exc:
            self._audit_error(session, actor, "exports.delete", exc, export_id)
            raise
        except Exception as exc:
            public = AppError(503, "EXPORT_DELETE_FAILED", "无法删除导出结果")
            self._audit_error(session, actor, "exports.delete", public, export_id)
            raise public from exc

    @staticmethod
    def authorize_export_asset(session: Session, actor: User, asset: Asset) -> Asset:
        job = session.scalar(select(ExportJob).where(ExportJob.result_asset_id == asset.id))
        if job is None or (job.requester_user_id != actor.id and actor.role != "admin"):
            raise not_found("资产")
        if (
            job.status != "succeeded"
            or job.expires_at is None
            or ensure_utc(job.expires_at) <= utc_now()
        ):
            raise not_found("资产")
        ExportService._assert_snapshot_access(session, actor, job, "资产")
        return asset

    @staticmethod
    def _by_idempotency_key(
        session: Session, actor: User, idempotency_key: str
    ) -> ExportJob | None:
        return session.scalar(
            select(ExportJob).where(
                ExportJob.requester_user_id == actor.id,
                ExportJob.idempotency_key == idempotency_key,
            )
        )

    def _replay(
        self, session: Session, actor: User, job: ExportJob, digest: str
    ) -> OperationResult:
        if job.request_hash != digest:
            raise conflict(
                "IDEMPOTENCY_PAYLOAD_CONFLICT", "同一幂等键对应了不同请求内容"
            )
        self._refresh_expiration(job)
        self._assert_job_access(session, actor, job)
        asset = session.get(Asset, job.result_asset_id) if job.result_asset_id else None
        self.audit.record(
            session,
            actor,
            "exports.replay",
            "export_job",
            job.id,
            details={"format": job.format, "status": job.status},
        )
        return OperationResult(export_job_dict(job, asset), 200, True)

    @staticmethod
    def _all_authorized_tasks(session: Session, actor: User) -> list[RecognitionTask]:
        statement = select(RecognitionTask)
        if actor.role == "reviewer":
            statement = statement.where(RecognitionTask.assignee_user_id == actor.id)
        elif actor.role != "admin":
            statement = statement.where(RecognitionTask.owner_user_id == actor.id)
        tasks = list(
            session.scalars(
                statement.order_by(RecognitionTask.id).limit(MAX_TASKS + 1)
            ).all()
        )
        if len(tasks) > MAX_TASKS:
            raise bad_request(
                "EXPORT_TASK_LIMIT_EXCEEDED",
                f"当前可授权任务超过{MAX_TASKS}个，请显式缩小导出范围",
            )
        return tasks

    @staticmethod
    def _authorized_tasks(
        session: Session, actor: User, task_ids: list[str], resource: str
    ) -> list[RecognitionTask]:
        statement = select(RecognitionTask).where(RecognitionTask.id.in_(task_ids))
        if actor.role == "reviewer":
            statement = statement.where(RecognitionTask.assignee_user_id == actor.id)
        elif actor.role != "admin":
            statement = statement.where(RecognitionTask.owner_user_id == actor.id)
        tasks = list(session.scalars(statement).all())
        if len(tasks) != len(set(task_ids)):
            raise not_found(resource)
        return sorted(tasks, key=lambda task: task.id)

    @staticmethod
    def _authorized_job(session: Session, actor: User, export_id: str) -> ExportJob:
        job = session.get(ExportJob, export_id)
        if job is None:
            raise not_found("导出")
        ExportService._assert_job_access(session, actor, job)
        return job

    @staticmethod
    def _assert_job_access(session: Session, actor: User, job: ExportJob) -> None:
        if job.requester_user_id != actor.id and actor.role != "admin":
            raise not_found("导出")
        ExportService._assert_snapshot_access(session, actor, job, "导出")

    @staticmethod
    def _assert_snapshot_access(
        session: Session, actor: User, job: ExportJob, resource: str
    ) -> None:
        scope = job.scope_json
        if not isinstance(scope, dict) or not isinstance(scope.get("task_ids"), list):
            raise not_found(resource)
        task_ids = scope["task_ids"]
        if (
            len(task_ids) > MAX_TASKS
            or any(not isinstance(task_id, str) for task_id in task_ids)
            or len(set(task_ids)) != len(task_ids)
        ):
            raise not_found(resource)
        if task_ids:
            ExportService._authorized_tasks(session, actor, task_ids, resource)

    def _build_snapshot(
        self, session: Session, actor: User, job: ExportJob
    ) -> ExportSnapshot:
        scope = job.scope_json
        self._assert_snapshot_access(session, actor, job, "导出")
        task_ids = list(scope["task_ids"])
        tasks = self._authorized_tasks(session, actor, task_ids, "导出") if task_ids else []
        include = scope.get("include")
        if not isinstance(include, dict) or any(
            not isinstance(include.get(name), bool)
            for name in ("original_assets", "derived_assets", "attempts", "review_actions")
        ):
            raise AppError(500, "EXPORT_DATA_INVALID", "导出授权快照无效")
        task_items: list[dict[str, Any]] = []
        sources: list[SourceAsset] = []
        seen_sources: set[str] = set()
        for task in tasks:
            item = self._task_data(session, task, include, sources, seen_sources)
            task_items.append(item)
        document = {
            "schema_version": SCHEMA_VERSION,
            "include": {name: include[name] for name in sorted(include)},
            "tasks": task_items,
        }
        return ExportSnapshot(document, sources)

    def _task_data(
        self,
        session: Session,
        task: RecognitionTask,
        include: dict[str, bool],
        sources: list[SourceAsset],
        seen_sources: set[str],
    ) -> dict[str, Any]:
        final_pattern = session.get(Pattern, task.final_pattern_id) if task.final_pattern_id else None
        item: dict[str, Any] = {
            "id": task.id,
            "status": task.status,
            "priority": task.priority,
            "owner_user_id": task.owner_user_id,
            "assignee_user_id": task.assignee_user_id,
            "original_asset_id": task.original_asset_id,
            "current_asset_version_id": task.current_asset_version_id,
            "current_attempt_id": task.current_attempt_id,
            "final_pattern_id": task.final_pattern_id,
            "final_pattern": self._pattern_data(final_pattern),
            "final_outcome": task.final_outcome,
            "confirmed_by": task.confirmed_by,
            "confirmed_at": isoformat(task.confirmed_at),
            "last_error_code": task.last_error_code,
            "created_at": isoformat(task.created_at),
            "updated_at": isoformat(task.updated_at),
            "completed_at": isoformat(task.completed_at),
            "archived_at": isoformat(task.archived_at),
        }
        if include["original_assets"]:
            original = session.get(Asset, task.original_asset_id)
            item["original_assets"] = [self._asset_data(original)] if original else []
            if original is not None:
                self._add_source(sources, seen_sources, task.id, original, "original")
        if include["derived_assets"]:
            versions = session.scalars(
                select(AssetVersion)
                .where(
                    AssetVersion.task_id == task.id,
                    AssetVersion.derived_asset_id.is_not(None),
                )
                .order_by(AssetVersion.version_no, AssetVersion.id)
            ).all()
            derived_items = []
            for version in versions:
                asset = session.get(Asset, version.derived_asset_id)
                derived_items.append(
                    {
                        "asset_version_id": version.id,
                        "version_no": version.version_no,
                        "parent_version_id": version.parent_version_id,
                        "root_version_id": version.root_version_id,
                        "base_asset_id": version.base_asset_id,
                        "derived_asset_id": version.derived_asset_id,
                        "operation_chain": version.operation_chain_json,
                        "schema_version": version.schema_version,
                        "content_sha256": version.content_sha256,
                        "created_by": version.created_by,
                        "creation_reason": version.creation_reason,
                        "created_at": isoformat(version.created_at),
                        "asset": self._asset_data(asset) if asset else None,
                    }
                )
                if asset is not None:
                    self._add_source(sources, seen_sources, task.id, asset, "derived")
            item["derived_assets"] = derived_items
        if include["attempts"]:
            attempts = session.scalars(
                select(RecognitionAttempt)
                .where(RecognitionAttempt.task_id == task.id)
                .order_by(RecognitionAttempt.sequence_no, RecognitionAttempt.id)
            ).all()
            item["attempts"] = [self._attempt_data(session, attempt) for attempt in attempts]
        if include["review_actions"]:
            actions = session.scalars(
                select(ReviewAction)
                .where(ReviewAction.task_id == task.id)
                .order_by(ReviewAction.created_at, ReviewAction.id)
            ).all()
            item["review_actions"] = [self._review_action_data(action) for action in actions]
        return item

    @staticmethod
    def _attempt_data(session: Session, attempt: RecognitionAttempt) -> dict[str, Any]:
        model = session.get(ModelVersion, attempt.model_version_id)
        config = session.get(ConfigVersion, attempt.config_version_id)
        candidates = session.scalars(
            select(Candidate)
            .where(Candidate.attempt_id == attempt.id)
            .order_by(Candidate.rank, Candidate.id)
        ).all()
        candidate_items = []
        for candidate in candidates:
            pattern = session.get(Pattern, candidate.pattern_id)
            candidate_items.append(
                {
                    "id": candidate.id,
                    "rank": candidate.rank,
                    "pattern_id": candidate.pattern_id,
                    "pattern": ExportService._pattern_data(pattern),
                    "distance": candidate.distance,
                    "distance_squared": candidate.distance_squared,
                    "margin": candidate.margin,
                    "similarity_score": candidate.similarity_score,
                    "gate_passed": candidate.gate_passed,
                    "evidence": candidate.evidence_json,
                    "created_at": isoformat(candidate.created_at),
                }
            )
        return {
            "id": attempt.id,
            "task_id": attempt.task_id,
            "parent_attempt_id": attempt.parent_attempt_id,
            "sequence_no": attempt.sequence_no,
            "trigger_type": attempt.trigger_type,
            "input_asset_version_id": attempt.input_asset_version_id,
            "model_version_id": attempt.model_version_id,
            "config_version_id": attempt.config_version_id,
            "input_sha256": attempt.input_sha256,
            "status": attempt.status,
            "requested_by": attempt.requested_by,
            "started_at": isoformat(attempt.started_at),
            "finished_at": isoformat(attempt.finished_at),
            "duration_ms": attempt.duration_ms,
            "quality": attempt.quality_json,
            "diagnostics": attempt.diagnostics_json,
            "error_code": attempt.error_code,
            "created_at": isoformat(attempt.created_at),
            "updated_at": isoformat(attempt.updated_at),
            "candidates": candidate_items,
            "model_version": ExportService._model_data(model),
            "config_version": ExportService._config_data(config),
        }

    @staticmethod
    def _model_data(model: ModelVersion | None) -> dict[str, Any] | None:
        if model is None:
            return None
        return {
            "id": model.id,
            "version": model.version,
            "parent_model_version_id": model.parent_model_version_id,
            "algorithm_name": model.algorithm_name,
            "algorithm_version": model.algorithm_version,
            "schema_version": model.schema_version,
            "config_version_id": model.config_version_id,
            "dataset_manifest_hash": model.dataset_manifest_hash,
            "artifact_manifest_hash": model.artifact_manifest_hash,
            "data_origin": model.data_origin,
            "is_synthetic": model.is_synthetic,
            "thresholds": model.thresholds_json,
            "seed": model.seed_json,
            "created_at": isoformat(model.created_at),
            "published_at": isoformat(model.published_at),
        }

    @staticmethod
    def _config_data(config: ConfigVersion | None) -> dict[str, Any] | None:
        if config is None:
            return None
        return {
            "id": config.id,
            "name": config.name,
            "version": config.version,
            "schema_version": config.schema_version,
            "config": config.config_json,
            "sha256": config.sha256,
            "created_at": isoformat(config.created_at),
            "published_at": isoformat(config.published_at),
        }

    @staticmethod
    def _review_action_data(action: ReviewAction) -> dict[str, Any]:
        return {
            "id": action.id,
            "task_id": action.task_id,
            "attempt_id": action.attempt_id,
            "asset_version_id": action.asset_version_id,
            "actor_user_id": action.actor_user_id,
            "action_type": action.action_type,
            "from_status": action.from_status,
            "to_status": action.to_status,
            "from_lock_version": action.from_lock_version,
            "to_lock_version": action.to_lock_version,
            "payload": action.payload_json,
            "undo_of_action_id": action.undo_of_action_id,
            "created_at": isoformat(action.created_at),
        }

    @staticmethod
    def _pattern_data(pattern: Pattern | None) -> dict[str, Any] | None:
        if pattern is None:
            return None
        return {"id": pattern.id, "code": pattern.code, "name": pattern.name}

    @staticmethod
    def _asset_data(asset: Asset) -> dict[str, Any]:
        return {
            "id": asset.id,
            "original_filename": asset.original_filename,
            "media_type": asset.media_type,
            "detected_format": asset.detected_format,
            "byte_size": asset.byte_size,
            "width": asset.width,
            "height": asset.height,
            "channels": asset.channels,
            "color_mode": asset.color_mode,
            "has_alpha": asset.has_alpha,
            "sha256": asset.sha256,
            "kind": asset.kind,
            "status": asset.status,
            "created_at": isoformat(asset.created_at),
        }

    @staticmethod
    def _add_source(
        sources: list[SourceAsset],
        seen: set[str],
        task_id: str,
        asset: Asset,
        kind: str,
    ) -> None:
        if asset.id in seen or asset.status != "active":
            return
        seen.add(asset.id)
        sources.append(
            SourceAsset(
                task_id=task_id,
                asset_id=asset.id,
                kind=kind,
                storage_key=asset.storage_key,
                extension=IMAGE_EXTENSIONS.get(asset.detected_format.upper(), ".bin"),
                sha256=asset.sha256,
                byte_size=asset.byte_size,
            )
        )

    def _write_json(self, temporary: Path, snapshot: ExportSnapshot) -> tuple[int, int, int]:
        data = self._canonical(snapshot.document)
        self._check_structured_size(len(data))
        with temporary.open("wb") as stream:
            stream.write(data)
        tasks = snapshot.document["tasks"]
        return len(tasks), 1, self._document_asset_count(tasks)

    def _write_csv(self, temporary: Path, snapshot: ExportSnapshot) -> tuple[int, int, int]:
        output = io.StringIO(newline="")
        writer = csv.DictWriter(output, fieldnames=CSV_COLUMNS, lineterminator="\r\n")
        writer.writeheader()
        for task in snapshot.document["tasks"]:
            pattern = task.get("final_pattern") or {}
            row = {
                "task_id": task["id"],
                "status": task["status"],
                "priority": task["priority"],
                "owner_user_id": task["owner_user_id"],
                "assignee_user_id": task["assignee_user_id"],
                "current_asset_version_id": task["current_asset_version_id"],
                "current_attempt_id": task["current_attempt_id"],
                "final_pattern_id": task["final_pattern_id"],

                "final_pattern_code": pattern.get("code") if pattern else None,
                "final_pattern_name": pattern.get("name") if pattern else None,
                "final_outcome": task["final_outcome"],
                "confirmed_by": task["confirmed_by"],
                "confirmed_at": task["confirmed_at"],
                "created_at": task["created_at"],
                "updated_at": task["updated_at"],
                "completed_at": task["completed_at"],
                "archived_at": task["archived_at"],
                "last_error_code": task["last_error_code"],
                "original_assets_json": self._json_text(task.get("original_assets", [])),
                "derived_assets_json": self._json_text(task.get("derived_assets", [])),
                "attempts_json": self._json_text(task.get("attempts", [])),
                "review_actions_json": self._json_text(task.get("review_actions", [])),
            }
            writer.writerow({key: safe_csv_cell(row[key]) for key in CSV_COLUMNS})
        data = output.getvalue().encode("utf-8-sig")
        self._check_structured_size(len(data))
        with temporary.open("wb") as stream:
            stream.write(data)
        tasks = snapshot.document["tasks"]
        return len(tasks), 1, self._document_asset_count(tasks)

    def _write_zip(self, temporary: Path, snapshot: ExportSnapshot) -> tuple[int, int, int]:
        if len(snapshot.sources) > MAX_SOURCE_FILES:
            raise AppError(413, "EXPORT_FILE_LIMIT_EXCEEDED", "导出图像数量超过限制")
        declared_total = sum(source.byte_size for source in snapshot.sources)
        if declared_total > MAX_TOTAL_SOURCE_BYTES:
            raise AppError(413, "EXPORT_TOTAL_BYTES_EXCEEDED", "导出图像累计大小超过限制")
        data = self._canonical(snapshot.document)
        self._check_structured_size(len(data))
        entries: list[dict[str, Any]] = [
            {
                "entry": "data.json",
                "sha256": hashlib.sha256(data).hexdigest(),
                "byte_size": len(data),
                "task_id": None,
                "asset_id": None,
                "kind": "data",
            }
        ]
        names = {"data.json", "manifest.json"}
        total_source_bytes = 0
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("data.json", data)
            for source in snapshot.sources:
                entry = safe_zip_entry_name(
                    f"tasks/{source.task_id}/{source.kind}/{source.asset_id}{source.extension}"
                )
                if entry in names:
                    raise AppError(500, "EXPORT_DATA_INVALID", "导出ZIP条目重复")
                names.add(entry)
                written, total_source_bytes = self._write_zip_source(
                    archive, entry, source, total_source_bytes
                )
                entries.append(
                    {
                        "entry": entry,
                        "sha256": written[0],
                        "byte_size": written[1],
                        "task_id": source.task_id,
                        "asset_id": source.asset_id,
                        "kind": source.kind,
                    }
                )
            manifest = self._canonical(
                {"schema_version": MANIFEST_SCHEMA_VERSION, "entries": entries}
            )
            self._check_structured_size(len(manifest))
            archive.writestr("manifest.json", manifest)
        return len(snapshot.document["tasks"]), len(entries) + 1, len(entries) - 1

    def _write_zip_source(
        self,
        archive: zipfile.ZipFile,
        entry: str,
        source: SourceAsset,
        total_source_bytes: int,
    ) -> tuple[tuple[str, int], int]:
        limit = self.storage.max_upload_bytes
        if source.byte_size > limit:
            raise AppError(413, "EXPORT_SOURCE_TOO_LARGE", "源资产超过单文件大小限制")
        try:
            path = self.storage.path_for(source.storage_key)
            if path.stat().st_size > limit:
                raise AppError(413, "EXPORT_SOURCE_TOO_LARGE", "源资产超过单文件大小限制")
            digest = hashlib.sha256()
            size = 0
            with path.open("rb") as stream, archive.open(entry, "w", force_zip64=True) as target:
                while True:
                    chunk = stream.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    total_source_bytes += len(chunk)
                    if size > limit:
                        raise AppError(413, "EXPORT_SOURCE_TOO_LARGE", "源资产超过单文件大小限制")
                    if total_source_bytes > MAX_TOTAL_SOURCE_BYTES:
                        raise AppError(
                            413, "EXPORT_TOTAL_BYTES_EXCEEDED", "导出图像累计大小超过限制"
                        )
                    digest.update(chunk)
                    target.write(chunk)
        except AppError:
            raise
        except (FileNotFoundError, OSError) as exc:
            raise AppError(503, "EXPORT_SOURCE_UNAVAILABLE", "受控源资产不可用") from exc
        if size != source.byte_size or digest.hexdigest() != source.sha256:
            raise AppError(503, "EXPORT_SOURCE_UNAVAILABLE", "受控源资产内容已变化")
        return (digest.hexdigest(), size), total_source_bytes

    @staticmethod
    def _document_asset_count(tasks: list[dict[str, Any]]) -> int:
        asset_ids: set[str] = set()
        for task in tasks:
            for asset in task.get("original_assets", []):
                asset_ids.add(asset["id"])
            for version in task.get("derived_assets", []):
                asset = version.get("asset")
                if asset is not None:
                    asset_ids.add(asset["id"])
        return len(asset_ids)

    @staticmethod
    def _json_text(value: Any) -> str:
        return ExportService._canonical(value).decode("utf-8")

    @staticmethod
    def _canonical(value: Any) -> bytes:
        try:
            return canonical_json_bytes(value)
        except AppError as exc:
            raise AppError(500, "EXPORT_DATA_INVALID", "导出数据无法安全序列化") from exc

    @staticmethod
    def _check_structured_size(size: int) -> None:
        if size > MAX_STRUCTURED_BYTES:
            raise AppError(413, "EXPORT_OUTPUT_TOO_LARGE", "导出结构化数据超过大小限制")

    @staticmethod
    def _public_generation_error(exc: Exception) -> AppError:
        if isinstance(exc, AppError):
            if exc.code in _PUBLIC_GENERATION_CODES:
                return exc
            if exc.status_code == 413:
                return AppError(413, "EXPORT_OUTPUT_TOO_LARGE", "导出结果超过大小限制")
        if isinstance(exc, OSError):
            return AppError(503, "STORAGE_INSUFFICIENT", "无法安全读写导出文件")
        return AppError(500, "EXPORT_GENERATION_FAILED", "导出生成失败")

    @staticmethod
    def _refresh_expiration(job: ExportJob) -> None:
        if (
            job.status == "succeeded"
            and job.expires_at is not None
            and ensure_utc(job.expires_at) <= utc_now()
        ):
            job.status = "expired"

    def _audit_error(
        self,
        session: Session,
        actor: User,
        action: str,
        error: AppError,
        resource_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        session.rollback()
        result = "denied" if error.status_code in {403, 404, 409, 410} else "failure"
        try:
            with session.begin():
                self.audit.record(
                    session,
                    actor,
                    action,
                    "export_job",
                    resource_id,
                    result=result,
                    error_code=error.code,
                    details=details or {},
                )
        except Exception:
            session.rollback()


def export_job_dict(job: ExportJob, asset: Asset | None = None) -> dict[str, Any]:
    scope = job.scope_json if isinstance(job.scope_json, dict) else {}
    task_ids = scope.get("task_ids") if isinstance(scope.get("task_ids"), list) else []
    include = scope.get("include") if isinstance(scope.get("include"), dict) else {}
    metadata = asset.metadata_json if asset is not None and isinstance(asset.metadata_json, dict) else {}
    include_flags = {
        name: bool(include.get(name, False))
        for name in ("original_assets", "derived_assets", "attempts", "review_actions")
    }
    return {
        "id": job.id,
        "export_id": job.id,
        "format": job.format,
        "status": job.status,
        "scope": {"task_ids": list(task_ids), "include": include_flags},
        "include": include_flags,
        "task_count": len(task_ids),
        "asset_count": int(metadata.get("asset_count", 0)),
        "row_count": job.row_count,
        "file_count": job.file_count,
        "byte_size": job.byte_size,
        "result_asset_id": job.result_asset_id,
        "sha256": asset.sha256 if asset is not None else None,
        "error_code": job.error_code,
        "error": ERROR_MESSAGES.get(job.error_code or "", job.error_code) if job.error_code else None,
        "created_at": isoformat(job.created_at),
        "completed_at": isoformat(job.completed_at),
        "expires_at": isoformat(job.expires_at),
    }