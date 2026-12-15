from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import conflict, forbidden, not_found
from app.core.security import isoformat, utc_now
from app.models import Asset, IntakeDraft, Pattern, RecognitionTask, User
from app.repositories.common import paginate
from app.services.audit import AuditService
from app.services.patterns import pattern_dict

APPROVAL_ROLES = ("admin", "reviewer")
DRAFT_STATUSES = ("pending", "approved", "rejected", "superseded")


class IntakeDraftService:
    def __init__(self, audit: AuditService) -> None:
        self.audit = audit

    def list(
        self, session: Session, status: str | None, page: int, page_size: int
    ) -> dict[str, Any]:
        statement = select(IntakeDraft)
        if status:
            statement = statement.where(IntakeDraft.status == status)
        result = paginate(
            session,
            statement.order_by(IntakeDraft.created_at.desc()),
            page,
            page_size,
        )
        return {**result.as_dict(), "items": [draft_dict(session, item) for item in result.items]}

    def get(self, session: Session, draft_id: str) -> dict[str, Any]:
        draft = session.get(IntakeDraft, draft_id)
        if draft is None:
            raise not_found("待入库草稿")
        return draft_dict(session, draft)

    def approve(
        self,
        session: Session,
        actor: User,
        draft_id: str,
        *,
        proposed_code: str | None = None,
        proposed_name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        if actor.role not in APPROVAL_ROLES:
            raise forbidden()
        with session.begin():
            draft = self._pending(session, draft_id)
            now = utc_now()
            if actor.role == "admin":
                if draft.admin_approved_by:
                    raise conflict("DRAFT_ALREADY_APPROVED", "管理员已审批该草稿")
                draft.admin_approved_by = actor.id
                draft.admin_approved_at = now
            else:
                if draft.reviewer_approved_by:
                    raise conflict("DRAFT_ALREADY_APPROVED", "复核员已审批该草稿")
                draft.reviewer_approved_by = actor.id
                draft.reviewer_approved_at = now
            if proposed_code:
                draft.proposed_code = proposed_code.strip().upper()
            if proposed_name:
                draft.proposed_name = proposed_name.strip()
            if draft.admin_approved_by and draft.reviewer_approved_by:
                self._materialize(session, actor, draft, now, description)
            self.audit.record(
                session,
                actor,
                "intake_drafts.approve",
                "intake_draft",
                draft.id,
                details={
                    "task_id": draft.task_id,
                    "role": actor.role,
                    "materialized": draft.status == "approved",
                },
            )
            session.flush()
            return draft_dict(session, draft)

    def reject(
        self, session: Session, actor: User, draft_id: str, reason: str | None
    ) -> dict[str, Any]:
        if actor.role not in APPROVAL_ROLES:
            raise forbidden()
        with session.begin():
            draft = self._pending(session, draft_id)
            draft.status = "rejected"
            draft.decision_note = reason
            draft.decided_at = utc_now()
            self.audit.record(
                session,
                actor,
                "intake_drafts.reject",
                "intake_draft",
                draft.id,
                details={"task_id": draft.task_id, "role": actor.role},
            )
            session.flush()
            return draft_dict(session, draft)

    def _pending(self, session: Session, draft_id: str) -> IntakeDraft:
        draft = session.get(IntakeDraft, draft_id)
        if draft is None:
            raise not_found("待入库草稿")
        if draft.status != "pending":
            raise conflict("DRAFT_NOT_PENDING", "草稿当前状态不允许审批")
        return draft

    def _materialize(
        self,
        session: Session,
        actor: User,
        draft: IntakeDraft,
        now: Any,
        description: str | None,
    ) -> None:
        explicit_code = bool(draft.proposed_code)
        code = draft.proposed_code or f"INTAKE-{draft.id[:8].upper()}"
        if explicit_code and session.scalar(select(Pattern).where(Pattern.code == code)):
            raise conflict("DUPLICATE_CONTENT", "图案编码已存在")
        if not explicit_code:
            suffix = 1
            base = code
            while session.scalar(select(Pattern).where(Pattern.code == code)):
                suffix += 1
                code = f"{base}-{suffix}"
        name = (draft.proposed_name or _default_name(draft.intake_description) or "").strip()
        if not name:
            name = f"待入库纹样 {code}"
        pattern = Pattern(
            code=code,
            name=name[:128],
            description=description if description is not None else draft.intake_description,
        )
        session.add(pattern)
        session.flush()
        draft.resulting_pattern_id = pattern.id
        draft.status = "approved"
        draft.decided_at = now
        self.audit.record(
            session,
            actor,
            "intake_drafts.materialize",
            "pattern",
            pattern.id,
            details={"draft_id": draft.id, "task_id": draft.task_id, "code": code},
        )


def _default_name(description: str | None) -> str | None:
    if not description:
        return None
    collapsed = " ".join(description.split())
    return collapsed[:60] or None


def draft_dict(session: Session, draft: IntakeDraft) -> dict[str, Any]:
    task = session.get(RecognitionTask, draft.task_id)
    pattern = (
        session.get(Pattern, draft.resulting_pattern_id)
        if draft.resulting_pattern_id
        else None
    )
    reviewer = (
        session.get(User, draft.reviewer_approved_by) if draft.reviewer_approved_by else None
    )
    admin = session.get(User, draft.admin_approved_by) if draft.admin_approved_by else None
    asset = session.get(Asset, draft.source_asset_id) if draft.source_asset_id else None
    return {
        "draft_id": draft.id,
        "id": draft.id,
        "task_id": draft.task_id,
        "attempt_id": draft.attempt_id,
        "source_asset_id": draft.source_asset_id,
        "status": draft.status,
        "intake_description": draft.intake_description,
        "proposed_code": draft.proposed_code,
        "proposed_name": draft.proposed_name,
        "requires_both_roles": True,
        "approvals": {
            "reviewer": {
                "user_id": draft.reviewer_approved_by,
                "username": reviewer.username if reviewer else None,
                "approved_at": isoformat(draft.reviewer_approved_at),
            },
            "admin": {
                "user_id": draft.admin_approved_by,
                "username": admin.username if admin else None,
                "approved_at": isoformat(draft.admin_approved_at),
            },
        },
        "reviewer_approved_by": draft.reviewer_approved_by,
        "reviewer_approved_at": isoformat(draft.reviewer_approved_at),
        "admin_approved_by": draft.admin_approved_by,
        "admin_approved_at": isoformat(draft.admin_approved_at),
        "resulting_pattern_id": draft.resulting_pattern_id,
        "resulting_pattern": pattern_dict(pattern) if pattern else None,
        "decision_note": draft.decision_note,
        "decided_at": isoformat(draft.decided_at),
        "created_at": isoformat(draft.created_at),
        "updated_at": isoformat(draft.updated_at),
        "task": (
            {
                "task_id": task.id,
                "status": task.status,
                "owner_user_id": task.owner_user_id,
                "original_asset_id": task.original_asset_id,
            }
            if task
            else None
        ),
        "source_asset": (
            {
                "asset_id": asset.id,
                "original_filename": asset.original_filename,
                "media_type": asset.media_type,
            }
            if asset
            else None
        ),
    }