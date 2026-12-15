from __future__ import annotations

from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import bad_request, not_found
from app.core.security import isoformat, utc_now
from app.models import Asset, Pattern, Sample, SamplePattern, User
from app.repositories.common import paginate
from app.schemas.samples import SampleLabelInput
from app.services.assets import asset_dict
from app.services.audit import AuditService
from app.services.idempotency import IdempotencyService, OperationResult


class SampleService:
    def __init__(self, audit: AuditService, idempotency: IdempotencyService) -> None:
        self.audit = audit
        self.idempotency = idempotency

    def list(
        self,
        session: Session,
        page: int,
        page_size: int,
        filters: dict[str, Any],
    ) -> dict[str, Any]:
        statement = select(Sample).where(Sample.deleted_at.is_(None))
        for field in ("physical_tile_id", "import_batch_id", "split", "source", "label_status"):
            value = filters.get(field)
            if value is not None:
                statement = statement.where(getattr(Sample, field) == value)
        if filters.get("training_eligible") is not None:
            statement = statement.where(Sample.training_eligible == filters["training_eligible"])
        if filters.get("pattern_id"):
            statement = statement.where(
                select(SamplePattern.sample_id).where(
                    SamplePattern.sample_id == Sample.id,
                    SamplePattern.pattern_id == filters["pattern_id"],
                    SamplePattern.deleted_at.is_(None),
                ).exists()
            )
        result = paginate(session, statement.order_by(Sample.created_at.desc()), page, page_size)
        return {**result.as_dict(), "items": [self._brief(item) for item in result.items]}

    def get(self, session: Session, sample_id: str) -> dict[str, Any]:
        sample = self._get(session, sample_id)
        asset = session.get(Asset, sample.asset_id)
        labels = session.scalars(
            select(SamplePattern).where(
                SamplePattern.sample_id == sample.id, SamplePattern.deleted_at.is_(None)
            ).order_by(SamplePattern.label_role, SamplePattern.pattern_id)
        ).all()
        pattern_names = {
            pattern.id: pattern
            for pattern in session.scalars(
                select(Pattern).where(Pattern.id.in_({label.pattern_id for label in labels}))
            ).all()
        } if labels else {}
        return {
            **self._brief(sample),
            "asset": asset_dict(asset) if asset else None,
            "governance": sample.governance_json,
            "labels": [
                {
                    "pattern_id": label.pattern_id,
                    "pattern_code": pattern_names[label.pattern_id].code,
                    "pattern_name": pattern_names[label.pattern_id].name,
                    "label_role": label.label_role,
                    "confirmation_status": label.confirmation_status,
                    "mapping_source": label.mapping_source,
                    "confirmed_by": label.confirmed_by,
                    "confirmed_at": isoformat(label.confirmed_at),
                }
                for label in labels
            ],
        }

    def patch(self, session: Session, actor: User, sample_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        with session.begin():
            sample = self._get(session, sample_id)
            for field, value in changes.items():
                setattr(sample, field, value)
            session.flush()
            self.refresh_eligibility(session, sample)
            self.audit.record(session, actor, "samples.patch", "sample", sample.id, details=changes)
        return self.get(session, sample_id)

    def set_labels(
        self,
        session: Session,
        actor: User,
        sample_id: str,
        labels: list[SampleLabelInput],
        idempotency_key: str,
    ) -> OperationResult:
        payload = {
            "sample_id": sample_id,
            "labels": [label.model_dump(mode="json") for label in labels],
        }

        def handler() -> tuple[dict[str, Any], int, str | None, str | None]:
            sample = self._get(session, sample_id)
            self._apply_labels(session, actor, sample, labels, "manual")
            self.audit.record(
                session,
                actor,
                "samples.labels_confirm",
                "sample",
                sample.id,
                details={"label_count": len(labels)},
            )
            return {"sample_id": sample.id, "training_eligible": sample.training_eligible, "label_status": sample.label_status, "ineligible_reason": sample.ineligible_reason}, 200, "sample", sample.id

        return self.idempotency.execute(session, actor, "sample_labels", idempotency_key, payload, handler)

    def reject(self, session: Session, actor: User, sample_id: str, reason: str) -> dict[str, Any]:
        with session.begin():
            sample = self._get(session, sample_id)
            sample.label_status = "rejected"
            sample.training_eligible = False
            sample.ineligible_reason = reason
            self.audit.record(session, actor, "samples.reject", "sample", sample.id, details={"reason": reason})
        return self.get(session, sample_id)

    def delete(self, session: Session, actor: User, sample_id: str) -> None:
        with session.begin():
            sample = self._get(session, sample_id)
            sample.deleted_at = utc_now()
            sample.training_eligible = False
            sample.ineligible_reason = "SAMPLE_DELETED"
            self.audit.record(session, actor, "samples.delete", "sample", sample.id)

    def refresh_eligibility(self, session: Session, sample: Sample) -> None:
        labels = session.scalars(
            select(SamplePattern).where(
                SamplePattern.sample_id == sample.id, SamplePattern.deleted_at.is_(None)
            )
        ).all()
        primary = [label for label in labels if label.label_role == "primary"]
        reason: str | None = None
        if len(primary) != 1:
            reason = "PRIMARY_LABEL_AMBIGUOUS"
        elif any(label.confirmation_status == "pending" for label in labels):
            reason = "LABEL_CONFIRMATION_PENDING"
        elif primary[0].confirmation_status != "confirmed":
            reason = "PRIMARY_LABEL_NOT_CONFIRMED"
        elif any(label.confirmation_status == "rejected" for label in labels):
            reason = "LABEL_REJECTED"
        elif not sample.physical_tile_id or not sample.capture_batch_id or not sample.split:
            reason = "ISOLATION_FIELDS_REQUIRED"
        elif self._has_isolation_conflict(session, sample):
            reason = "SPLIT_ISOLATION_CONFLICT"
        if sample.label_status in {"rejected", "unable_to_determine", "unmapped"}:
            reason = sample.ineligible_reason or "LABEL_NOT_TRAINABLE"
        sample.training_eligible = reason is None
        sample.ineligible_reason = reason
        if reason is None:
            sample.label_status = "confirmed"
            sample.confirmed_at = sample.confirmed_at or utc_now()
        elif reason in {"PRIMARY_LABEL_AMBIGUOUS", "LABEL_CONFIRMATION_PENDING"}:
            sample.label_status = "ambiguous" if reason == "PRIMARY_LABEL_AMBIGUOUS" else "pending"

    def _apply_labels(
        self,
        session: Session,
        actor: User,
        sample: Sample,
        labels: list[SampleLabelInput],
        mapping_source: str,
    ) -> None:
        if sum(label.label_role == "primary" for label in labels) != 1:
            raise bad_request("IMPORT_MAPPING_INVALID", "必须且只能提供一个主标签")
        keys = {(str(label.pattern_id), label.label_role) for label in labels}
        if len(keys) != len(labels):
            raise bad_request("IMPORT_MAPPING_INVALID", "标签关联存在重复")
        patterns = session.scalars(
            select(Pattern).where(
                Pattern.id.in_([str(label.pattern_id) for label in labels]),
                Pattern.deleted_at.is_(None),
            )
        ).all()
        if len(patterns) != len(keys):
            raise bad_request("IMPORT_MAPPING_INVALID", "标签包含无效图案")
        existing = session.scalars(
            select(SamplePattern).where(SamplePattern.sample_id == sample.id)
        ).all()
        by_key = {(item.pattern_id, item.label_role): item for item in existing}
        now = utc_now()
        for item in existing:
            if (item.pattern_id, item.label_role) not in keys:
                item.deleted_at = now
        for label in labels:
            key = (str(label.pattern_id), label.label_role)
            item = by_key.get(key)
            if item is None:
                item = SamplePattern(
                    sample_id=sample.id,
                    pattern_id=key[0],
                    label_role=key[1],
                    mapping_source=mapping_source,
                    confirmation_status=label.confirmation_status,
                )
                session.add(item)
            item.deleted_at = None
            item.mapping_source = mapping_source
            item.confirmation_status = label.confirmation_status
            item.confirmed_by = actor.id if label.confirmation_status == "confirmed" else None
            item.confirmed_at = now if label.confirmation_status == "confirmed" else None
        session.flush()
        self.refresh_eligibility(session, sample)

    @staticmethod
    def _has_isolation_conflict(session: Session, sample: Sample) -> bool:
        conditions = []
        if sample.physical_tile_id:
            conditions.append(Sample.physical_tile_id == sample.physical_tile_id)
        if sample.capture_batch_id:
            conditions.append(Sample.capture_batch_id == sample.capture_batch_id)
        if not conditions:
            return False
        statement = select(Sample.id).where(
            Sample.id != sample.id,
            Sample.deleted_at.is_(None),
            Sample.training_eligible.is_(True),
            Sample.split != sample.split,
            or_(*conditions),
        ).limit(1)
        return session.scalar(statement) is not None

    @staticmethod
    def _get(session: Session, sample_id: str) -> Sample:
        sample = session.get(Sample, sample_id)
        if sample is None or sample.deleted_at is not None:
            raise not_found("样本")
        return sample

    @staticmethod
    def _brief(sample: Sample) -> dict[str, Any]:
        return {
            "id": sample.id,
            "asset_id": sample.asset_id,
            "import_batch_id": sample.import_batch_id,
            "source_task_id": sample.source_task_id,
            "source_attempt_id": sample.source_attempt_id,
            "source_asset_version_id": sample.source_asset_version_id,
            "physical_tile_id": sample.physical_tile_id,
            "capture_batch_id": sample.capture_batch_id,
            "variant": sample.variant,
            "split": sample.split,
            "source": sample.source,
            "data_origin": sample.data_origin,
            "relative_path": sample.relative_path,
            "sha256": sample.sha256,
            "label_status": sample.label_status,
            "training_eligible": sample.training_eligible,
            "ineligible_reason": sample.ineligible_reason,
            "confirmed_by": sample.confirmed_by,
            "confirmed_at": isoformat(sample.confirmed_at),
            "created_at": isoformat(sample.created_at),
            "updated_at": isoformat(sample.updated_at),
        }