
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

    def series(self, session: Session, days: int = 30) -> dict[str, Any]:
        """仪表盘时序：按天分桶的任务/识别/PR/注册/审计走势与分布，全部来自真实记录。"""
        from datetime import timedelta

        from app.models import (
            Candidate,
            CleaningJob,
            Pattern,
            PRPoolItem,
            User,
        )

        days = max(1, min(int(days), 180))
        now = utc_now()
        since = now - timedelta(days=days)
        day_keys = [(since + timedelta(days=offset)).strftime("%Y-%m-%d") for offset in range(days + 1)]

        def day_of(value: Any) -> str | None:
            if value is None:
                return None
            return ensure_utc(value).strftime("%Y-%m-%d")

        def empty_series() -> dict[str, int]:
            return {key: 0 for key in day_keys}

        def hourly() -> list[list[int]]:
            return [[0] * 24 for _ in range(7)]

        task_rows = session.execute(
            select(
                RecognitionTask.created_at,
                RecognitionTask.status,
                RecognitionTask.completed_at,
                RecognitionTask.clean_status,
                RecognitionTask.final_outcome,
                RecognitionTask.last_error_code,
            )
            .where(RecognitionTask.created_at >= since)
            .order_by(RecognitionTask.created_at)
            .limit(50_000)
        ).all()
        tasks_created = empty_series()
        tasks_completed = empty_series()
        tasks_failed = empty_series()
        task_hour_weekday = hourly()
        error_codes: dict[str, int] = {}
        outcomes: dict[str, int] = {}
        for created_at, status, completed_at, _clean, final_outcome, error_code in task_rows:
            key = day_of(created_at)
            if key in tasks_created:
                tasks_created[key] += 1
            local = ensure_utc(created_at).astimezone()
            task_hour_weekday[local.weekday()][local.hour] += 1
            if status in {"COMPLETED", "REVIEW_QUEUED"} and completed_at is not None:
                done_key = day_of(completed_at)
                if done_key in tasks_completed:
                    tasks_completed[done_key] += 1
                outcomes[final_outcome or status] = outcomes.get(final_outcome or status, 0) + 1
            if status == "FAILED":
                failed_key = day_of(created_at)
                if failed_key in tasks_failed:
                    tasks_failed[failed_key] += 1
                code = error_code or "UNKNOWN"
                error_codes[code] = error_codes.get(code, 0) + 1

        attempt_rows = session.execute(
            select(
                RecognitionAttempt.created_at,
                RecognitionAttempt.duration_ms,
                RecognitionAttempt.status,
                RecognitionAttempt.trigger_type,
            )
            .where(RecognitionAttempt.created_at >= since)
            .order_by(RecognitionAttempt.created_at)
            .limit(50_000)
        ).all()
        durations: list[float] = []
        durations_by_trigger: dict[str, list[float]] = {}
        daily_p50: dict[str, list[float]] = {key: [] for key in day_keys}
        attempts_status: dict[str, int] = {}
        for created_at, duration_ms, status, trigger_type in attempt_rows:
            attempts_status[status] = attempts_status.get(status, 0) + 1
            if duration_ms is None:
                continue
            value = float(duration_ms)
            durations.append(value)
            durations_by_trigger.setdefault(trigger_type, []).append(value)
            key = day_of(created_at)
            if key in daily_p50:
                daily_p50[key].append(value)

        cleaning_rows = session.execute(
            select(CleaningJob.created_at, CleaningJob.duration_ms, CleaningJob.status, CleaningJob.method)
            .where(CleaningJob.created_at >= since)
            .order_by(CleaningJob.created_at)
            .limit(20_000)
        ).all()
        cleaning_durations: list[float] = []
        cleaning_status: dict[str, int] = {}
        for _created_at, duration_ms, status, _method in cleaning_rows:
            cleaning_status[status] = cleaning_status.get(status, 0) + 1
            if duration_ms is not None:
                cleaning_durations.append(float(duration_ms))

        pr_rows = session.execute(
            select(PRPoolItem.created_at, PRPoolItem.status, PRPoolItem.user_label, PRPoolItem.match_level)
            .where(PRPoolItem.created_at >= since)
            .order_by(PRPoolItem.created_at)
            .limit(20_000)
        ).all()
        pr_created = empty_series()
        pr_status: dict[str, int] = {}
        pr_labels: dict[str, int] = {}
        pr_levels: dict[str, int] = {}
        for created_at, status, user_label, match_level in pr_rows:
            key = day_of(created_at)
            if key in pr_created:
                pr_created[key] += 1
            pr_status[status] = pr_status.get(status, 0) + 1
            pr_labels[user_label] = pr_labels.get(user_label, 0) + 1
            pr_levels[match_level or "none"] = pr_levels.get(match_level or "none", 0) + 1

        user_rows = session.execute(
            select(User.created_at, User.role, User.status).order_by(User.created_at).limit(20_000)
        ).all()
        signups = empty_series()
        roles: dict[str, int] = {}
        for created_at, role, _status in user_rows:
            roles[role] = roles.get(role, 0) + 1
            key = day_of(created_at)
            if key in signups:
                signups[key] += 1

        audit_rows = session.execute(
            select(AuditLog.occurred_at, AuditLog.action, AuditLog.result)
            .where(AuditLog.occurred_at >= since)
            .order_by(AuditLog.occurred_at)
            .limit(80_000)
        ).all()
        actions: dict[str, int] = {}
        audit_result_daily = {"success": empty_series(), "denied": empty_series(), "failure": empty_series()}
        for occurred_at, action, result in audit_rows:
            actions[action] = actions.get(action, 0) + 1
            key = day_of(occurred_at)
            if result in audit_result_daily and key in audit_result_daily[result]:
                audit_result_daily[result][key] += 1

        hit_rows = session.execute(
            select(Pattern.code, func.count(Candidate.id))
            .join(Pattern, Pattern.id == Candidate.pattern_id)
            .where(Candidate.rank == 1, Candidate.gate_passed.is_(True))
            .group_by(Pattern.code)
            .order_by(func.count(Candidate.id).desc())
            .limit(12)
        ).all()
        family_rows = session.execute(
            select(Pattern.parent_pattern_id, func.count(Pattern.id))
            .where(Pattern.deleted_at.is_(None))
            .group_by(Pattern.parent_pattern_id)
            .order_by(func.count(Pattern.id).desc())
            .limit(12)
        ).all()
        family_names: dict[str, str] = {}
        for parent_id, _count in family_rows:
            if parent_id and parent_id not in family_names:
                parent = session.get(Pattern, parent_id)
                family_names[parent_id] = parent.code if parent else parent_id
        pattern_status = dict(
            session.execute(
                select(Pattern.status, func.count(Pattern.id))
                .where(Pattern.deleted_at.is_(None))
                .group_by(Pattern.status)
            ).all()
        )

        def trimmed(values: list[float]) -> list[float]:
            if len(values) <= 400:
                return sorted(values)
            step = len(values) / 400
            return sorted(values[int(index * step)] for index in range(400))

        return {
            "days": days,
            "day_keys": day_keys,
            "tasks": {
                "created": tasks_created,
                "completed": tasks_completed,
                "failed": tasks_failed,
                "hour_weekday": task_hour_weekday,
                "outcomes": outcomes,
                "error_codes": error_codes,
            },
            "attempts": {
                "daily_p50_ms": {key: (nearest_rank(values, 0.5) if values else None) for key, values in daily_p50.items()},
                "durations_ms": trimmed(durations),
                "by_trigger_ms": {key: trimmed(values) for key, values in sorted(durations_by_trigger.items())},
                "status": attempts_status,
            },
            "cleaning": {
                "durations_ms": trimmed(cleaning_durations),
                "status": cleaning_status,
            },
            "pr_pool": {
                "created": pr_created,
                "status": pr_status,
                "labels": pr_labels,
                "levels": pr_levels,
            },
            "users": {"signups": signups, "roles": roles},
            "audit": {
                "actions": dict(sorted(actions.items(), key=lambda item: -item[1])[:15]),
                "result_daily": audit_result_daily,
            },
            "patterns": {
                "top_hits": [{"code": code, "count": count} for code, count in hit_rows],
                "families": [
                    {
                        "parent_id": parent_id,
                        "name": family_names.get(parent_id or "", "（无父目录）") if parent_id else "（无父目录）",
                        "count": count,
                    }
                    for parent_id, count in family_rows
                ],
                "status": pattern_status,
            },
            "generated_at": isoformat(now),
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