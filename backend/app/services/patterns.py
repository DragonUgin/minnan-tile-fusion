from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, conflict, not_found
from app.core.security import isoformat, utc_now
from app.models import (
    Asset,
    Candidate,
    Pattern,
    PatternAlias,
    RecognitionAttempt,
    RecognitionTask,
    Sample,
    SamplePattern,
    User,
)
from app.repositories.common import paginate
from app.services.audit import AuditService


class PatternService:
    def __init__(self, audit: AuditService) -> None:
        self.audit = audit

    def list(
        self,
        session: Session,
        page: int,
        page_size: int,
        query: str | None,
        status: str | None,
        *,
        only_active: bool = False,
    ) -> dict[str, Any]:
        statement = select(Pattern).where(Pattern.deleted_at.is_(None))
        if only_active:
            status = "active"
        if query:
            escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            statement = statement.where(
                or_(Pattern.code.ilike(f"%{escaped}%", escape="\\"), Pattern.name.ilike(f"%{escaped}%", escape="\\"))
            )
        if status:
            statement = statement.where(Pattern.status == status)
        result = paginate(session, statement.order_by(Pattern.code), page, page_size)
        return {**result.as_dict(), "items": [pattern_dict(item) for item in result.items]}

    def create(
        self,
        session: Session,
        actor: User,
        code: str,
        name: str,
        description: str | None,
        *,
        parent_pattern_id: str | None = None,
        color_variant: str | None = None,
    ) -> dict[str, Any]:
        code = code.upper()
        with session.begin():
            if session.scalar(select(Pattern).where(Pattern.code == code)):
                raise conflict("DUPLICATE_CONTENT", "图案编码已存在")
            pattern = Pattern(
                code=code,
                name=name,
                description=description,
                parent_pattern_id=parent_pattern_id,
                color_variant=color_variant,
            )
            session.add(pattern)
            session.flush()
            self.audit.record(session, actor, "patterns.create", "pattern", pattern.id, details={"code": code})
            return pattern_dict(pattern)

    def get(self, session: Session, actor: User, pattern_id: str) -> dict[str, Any]:
        pattern = self._visible_pattern(session, actor, pattern_id)
        data = pattern_dict(pattern)
        if actor.role in {"admin", "reviewer"}:
            data["sample_count"] = session.scalar(
                select(func.count()).select_from(SamplePattern).where(
                    SamplePattern.pattern_id == pattern.id, SamplePattern.deleted_at.is_(None)
                )
            ) or 0
        return data

    def patch(self, session: Session, actor: User, pattern_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        with session.begin():
            pattern = self._active(session, pattern_id)
            for field, value in changes.items():
                setattr(pattern, field, value)
            self.audit.record(session, actor, "patterns.patch", "pattern", pattern.id, details=changes)
            return pattern_dict(pattern)

    def delete(self, session: Session, actor: User, pattern_id: str) -> None:
        with session.begin():
            pattern = self._active(session, pattern_id)
            pattern.deleted_at = utc_now()
            pattern.status = "inactive"
            self.audit.record(session, actor, "patterns.delete", "pattern", pattern.id)

    def list_aliases(self, session: Session, actor: User, pattern_id: str, page: int, page_size: int) -> dict[str, Any]:
        pattern = self._visible_pattern(session, actor, pattern_id)
        statement = select(PatternAlias).where(
            PatternAlias.pattern_id == pattern.id, PatternAlias.deleted_at.is_(None)
        )
        result = paginate(session, statement.order_by(PatternAlias.alias_norm), page, page_size)
        return {**result.as_dict(), "items": [alias_dict(alias) for alias in result.items]}

    def create_alias(self, session: Session, actor: User, pattern_id: str, alias: str, source: str | None) -> dict[str, Any]:
        normalized = alias.casefold()
        with session.begin():
            pattern = self._active(session, pattern_id)
            duplicate = session.scalar(
                select(PatternAlias).where(
                    PatternAlias.alias_norm == normalized, PatternAlias.deleted_at.is_(None)
                )
            )
            if duplicate:
                raise conflict("DUPLICATE_CONTENT", "活跃别名已存在")
            record = PatternAlias(pattern_id=pattern.id, alias=alias, alias_norm=normalized, source=source)
            session.add(record)
            session.flush()
            self.audit.record(session, actor, "patterns.alias_create", "pattern_alias", record.id)
            return alias_dict(record)

    def delete_alias(self, session: Session, actor: User, alias_id: str) -> None:
        with session.begin():
            alias = session.get(PatternAlias, alias_id)
            if alias is None or alias.deleted_at is not None:
                raise not_found("图案别名")
            alias.deleted_at = utc_now()
            self.audit.record(session, actor, "patterns.alias_delete", "pattern_alias", alias.id)

    def reference_image(self, session: Session, pattern_id: str) -> tuple[Sample, Asset]:
        """返回 active 图案的有效参考样本与资产；不存在时抛稳定 404。"""
        pattern = session.get(Pattern, pattern_id)
        if pattern is None or pattern.deleted_at is not None or pattern.status != "active":
            raise not_found("图案")
        found = reference_sample_for_pattern(session, pattern.id)
        if found is None:
            raise AppError(404, "REFERENCE_IMAGE_NOT_FOUND", "参考图不存在")
        return found

    def _active(self, session: Session, pattern_id: str) -> Pattern:
        pattern = session.get(Pattern, pattern_id)
        if pattern is None or pattern.deleted_at is not None:
            raise not_found("图案")
        return pattern

    def _visible_pattern(self, session: Session, actor: User, pattern_id: str) -> Pattern:
        pattern = self._active(session, pattern_id)
        if actor.role in {"admin", "reviewer"}:
            return pattern
        # 普通用户可只读查看花砖库中所有启用纹样；停用纹样仍只对本人相关任务可见。
        if actor.role == "user" and pattern.status == "active":
            return pattern
        final_visible = select(RecognitionTask.id).where(
            RecognitionTask.owner_user_id == actor.id,
            RecognitionTask.final_pattern_id == pattern.id,
        ).exists()
        candidate_visible = (
            select(Candidate.id)
            .join(RecognitionAttempt, RecognitionAttempt.id == Candidate.attempt_id)
            .join(RecognitionTask, RecognitionTask.id == RecognitionAttempt.task_id)
            .where(RecognitionTask.owner_user_id == actor.id, Candidate.pattern_id == pattern.id)
            .exists()
        )
        if not session.scalar(select(or_(final_visible, candidate_visible))):
            raise not_found("图案")
        return pattern


REFERENCE_SELECTION_RULES = (
    "Sample.deleted_at IS NULL",
    "Sample.label_status = confirmed",
    "Sample.training_eligible = true",
    "Sample.split = train",
    "SamplePattern(label_role=primary, confirmation_status=confirmed, deleted_at IS NULL)",
    "Asset.status = active",
    "Sample.governance_json.reference_image = true",
)


def reference_samples_by_pattern(
    session: Session, pattern_ids: list[str] | set[str]
) -> dict[str, tuple[Sample, Asset]]:
    """一次批量解析候选参考样本，避免逐个候选查询（N+1）。

    选择规则：主标签已确认、训练资格、train 划分、资产 active，且 governance
    中 reference_image 为 true；同图案多张时按 relative_path 升序取第一张。
    """
    ids = sorted({str(pattern_id) for pattern_id in pattern_ids})
    if not ids:
        return {}
    rows = session.execute(
        select(SamplePattern.pattern_id, Sample, Asset)
        .join(Sample, Sample.id == SamplePattern.sample_id)
        .join(Asset, Asset.id == Sample.asset_id)
        .where(
            SamplePattern.pattern_id.in_(ids),
            SamplePattern.label_role == "primary",
            SamplePattern.confirmation_status == "confirmed",
            SamplePattern.deleted_at.is_(None),
            Sample.deleted_at.is_(None),
            Sample.label_status == "confirmed",
            Sample.training_eligible.is_(True),
            Sample.split == "train",
            Asset.status == "active",
        )
        .order_by(SamplePattern.pattern_id, Sample.relative_path.asc(), Sample.id)
    ).all()
    found: dict[str, tuple[Sample, Asset]] = {}
    for pattern_id, sample, asset in rows:
        if pattern_id in found:
            continue
        governance = sample.governance_json or {}
        if governance.get("reference_image") is True:
            found[str(pattern_id)] = (sample, asset)
    return found


def reference_sample_for_pattern(
    session: Session, pattern_id: str
) -> tuple[Sample, Asset] | None:
    return reference_samples_by_pattern(session, [pattern_id]).get(str(pattern_id))


def all_samples_by_pattern(
    session: Session, pattern_ids: list[str] | set[str]
) -> dict[str, list[tuple[Sample, Asset]]]:
    """批量返回每个款的全部有效库内样本（不做 reference_image 席位限制）。

    条件与 reference_samples_by_pattern 一致，但去掉 governance.reference_image
    限制，因此同款异地（不同 site_code）的样本都会出现；按档号/相对路径稳定排序。
    """
    ids = sorted({str(pattern_id) for pattern_id in pattern_ids})
    if not ids:
        return {}
    rows = session.execute(
        select(SamplePattern.pattern_id, Sample, Asset)
        .join(Sample, Sample.id == SamplePattern.sample_id)
        .join(Asset, Asset.id == Sample.asset_id)
        .where(
            SamplePattern.pattern_id.in_(ids),
            SamplePattern.label_role == "primary",
            SamplePattern.confirmation_status == "confirmed",
            SamplePattern.deleted_at.is_(None),
            Sample.deleted_at.is_(None),
            Sample.label_status == "confirmed",
            Sample.training_eligible.is_(True),
            Sample.split == "train",
            Asset.status == "active",
        )
        .order_by(
            SamplePattern.pattern_id,
            Sample.physical_tile_id.asc(),
            Sample.relative_path.asc(),
            Sample.id,
        )
    ).all()
    grouped: dict[str, list[tuple[Sample, Asset]]] = {}
    for pattern_id, sample, asset in rows:
        grouped.setdefault(str(pattern_id), []).append((sample, asset))
    return grouped


def sample_site_name(sample: Sample) -> str | None:
    """从导入治理 JSON 取地点名（_索引.csv 的“地点名”列）。"""
    governance = sample.governance_json or {}
    for key in ("site_name", "location", "place"):
        value = governance.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def sample_site_code(sample: Sample) -> str | None:
    governance = sample.governance_json or {}
    value = governance.get("site_code")
    return value.strip() if isinstance(value, str) and value.strip() else None


def pattern_dict(pattern: Pattern) -> dict[str, Any]:
    return {
        "id": pattern.id,
        "code": pattern.code,
        "name": pattern.name,
        "description": pattern.description,
        "parent_pattern_id": pattern.parent_pattern_id,
        "color_variant": pattern.color_variant,
        "status": pattern.status,
        "created_at": isoformat(pattern.created_at),
        "updated_at": isoformat(pattern.updated_at),
    }


def alias_dict(alias: PatternAlias) -> dict[str, Any]:
    return {
        "id": alias.id,
        "pattern_id": alias.pattern_id,
        "alias": alias.alias,
        "source": alias.source,
        "created_at": isoformat(alias.created_at),
    }