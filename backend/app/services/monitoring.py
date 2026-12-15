
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.algorithms.model_package import (
    ARRAYS_FILENAME,
    MANIFEST_FILENAME,
    load_package,
    validate_semantics,
)
from app.core.errors import AppError
from app.core.metrics import nearest_rank
from app.core.security import ensure_utc, isoformat, utc_now
from app.models import AuditLog, ExternalReviewJob, RecognitionAttempt, RecognitionTask
from app.repositories.common import paginate
from app.services.models import ModelService
from app.storage.local import LocalStorage


class MonitoringService:
    def __init__(self, storage: LocalStorage, models: ModelService) -> None:
        self.storage = storage
        self.models = models

    def ready(self, session: Session) -> dict[str, Any]:
        session.execute(text("SELECT 1"))
        storage_ready = self.storage.probe()
        current = self.models.repository.current(session)
        model_ready = False
        if current and current.status == "published" and current.model_storage_key:
            try:
                package_dir = self.storage.path_for(current.model_storage_key)
                if (
                    package_dir.is_dir()
                    and (package_dir / MANIFEST_FILENAME).is_file()
                    and (package_dir / ARRAYS_FILENAME).is_file()
                ):
                    package = load_package(package_dir)
                    validate_semantics(package.manifest, package.arrays)
                    model_ready = True
            except Exception:
                model_ready = False
        if not storage_ready:
            raise AppError(503, "STORAGE_INSUFFICIENT", "受控存储不可写")
        if not model_ready:
            raise AppError(503, "MODEL_NOT_PUBLISHED", "默认模型未发布或模型包不可用")
        return {"status": "ready", "checks": {"database": True, "storage": True, "default_model": True}}

    def overview(self, session: Session, queue_backlog: int) -> dict[str, Any]:
        now = utc_now()
        task_counts = dict(
            session.execute(
                select(RecognitionTask.status, func.count(RecognitionTask.id)).group_by(RecognitionTask.status)
            ).all()
        )
        failures = [
            {"error_code": code or "UNKNOWN", "count": count}
            for code, count in session.execute(
                select(RecognitionAttempt.error_code, func.count(RecognitionAttempt.id))
                .where(RecognitionAttempt.status == "failed")
                .group_by(RecognitionAttempt.error_code)
            ).all()
        ]
        failed_tasks = [
            {"error_code": code or "UNKNOWN", "count": count}
            for code, count in session.execute(
                select(RecognitionTask.last_error_code, func.count(RecognitionTask.id))
                .where(RecognitionTask.status == "FAILED")
                .group_by(RecognitionTask.last_error_code)
            ).all()
        ]
        external = dict(
            session.execute(
                select(ExternalReviewJob.status, func.count(ExternalReviewJob.id)).group_by(ExternalReviewJob.status)
            ).all()
        )
        attempt_counts = dict(
            session.execute(
                select(RecognitionAttempt.status, func.count(RecognitionAttempt.id)).group_by(
                    RecognitionAttempt.status
                )
            ).all()
        )
        active_attempt_rows = session.execute(
            select(RecognitionAttempt.status, RecognitionAttempt.created_at, RecognitionAttempt.started_at)
            .where(RecognitionAttempt.status.in_(("queued", "running")))
            .order_by(RecognitionAttempt.created_at.desc())
            .limit(10_000)
        ).all()
        queued_waits: list[float] = []
        running_durations: list[float] = []
        for status, created_at, started_at in active_attempt_rows:
            reference = created_at if status == "queued" else started_at or created_at
            elapsed_ms = (now - ensure_utc(reference)).total_seconds() * 1000
            if status == "queued":
                queued_waits.append(elapsed_ms)
            else:
                running_durations.append(elapsed_ms)

        queued_attempts = attempt_counts.get("queued", 0)
        running_attempts = attempt_counts.get("running", 0)
        external_pending = external.get("pending", 0)
        external_submitted = external.get("submitted", 0)
        return {
            "tasks": task_counts,
            "failed_attempts": failures,
            "failed_tasks": failed_tasks,
            "external_jobs": external,
            "recognition_queue_backlog": queue_backlog,
            "queue": {
                "recognition": {
                    "in_memory_backlog": queue_backlog,
                    "queued_attempts": queued_attempts,
                    "running_attempts": running_attempts,
                    "active_attempts": queued_attempts + running_attempts,
                },
                "external_review": {
                    "backlog": external_pending + external_submitted,
                    "pending": external_pending,
                    "submitted": external_submitted,
                    "running": external.get("running", 0),
                },
            },
            "attempt_timing": {
                "unit": "ms",
                "sample_limit": 10_000,
                "queued": self._duration_stats(queued_waits),
                "running": self._duration_stats(running_durations),
            },
            "storage": self.storage.usage(),
            "collected_at": isoformat(now),
        }

    def audit_logs(
        self,
        session: Session,
        page: int,
        page_size: int,
        filters: dict[str, Any],
    ) -> dict[str, Any]:
        statement = select(AuditLog)
        for field in ("actor_user_id", "resource_type", "resource_id", "action", "result", "request_id"):
            value = filters.get(field)
            if value:
                statement = statement.where(getattr(AuditLog, field) == value)
        if filters.get("from_time"):
            statement = statement.where(AuditLog.occurred_at >= filters["from_time"])
        if filters.get("to_time"):
            statement = statement.where(AuditLog.occurred_at <= filters["to_time"])
        result = paginate(session, statement.order_by(AuditLog.occurred_at.desc(), AuditLog.id), page, page_size)
        return {
            **result.as_dict(),
            "items": [
                {
                    "id": item.id,
                    "occurred_at": isoformat(item.occurred_at),
                    "actor_user_id": item.actor_user_id,
                    "actor_role_snapshot": item.actor_role_snapshot,
                    "action": item.action,
                    "resource_type": item.resource_type,
                    "resource_id": item.resource_id,
                    "request_id": item.request_id,
                    "result": item.result,
                    "error_code": item.error_code,
                    "details": item.details_json,
                    "source_summary": item.source_summary,
                }
                for item in result.items
            ],
        }

    @staticmethod
    def _duration_stats(values: list[float]) -> dict[str, Any]:
        return {
            "sample_count": len(values),
            "avg": sum(values) / len(values) if values else None,
            "p50": nearest_rank(values, 0.50),
            "p95": nearest_rank(values, 0.95),
        }

    @staticmethod
    def recognition_metrics(session: Session) -> dict[str, Any]:
        rows = session.execute(
            select(
                RecognitionAttempt.duration_ms,
                RecognitionAttempt.trigger_type,
                RecognitionAttempt.status,
            )
            .where(RecognitionAttempt.duration_ms.is_not(None))
            .order_by(RecognitionAttempt.created_at.desc())
            .limit(10_000)
        ).all()
        values: list[float] = []
        by_trigger_type: dict[str, list[float]] = {}
        by_status: dict[str, list[float]] = {}
        for duration_ms, trigger_type, status in rows:
            value = float(duration_ms)
            values.append(value)
            by_trigger_type.setdefault(trigger_type, []).append(value)
            by_status.setdefault(status, []).append(value)
        return {
            **MonitoringService._duration_stats(values),
            "unit": "ms",
            "sample_limit": 10_000,
            "by_trigger_type": {
                key: MonitoringService._duration_stats(group)
                for key, group in sorted(by_trigger_type.items())
            },
            "by_status": {
                key: MonitoringService._duration_stats(group)
                for key, group in sorted(by_status.items())
            },
        }