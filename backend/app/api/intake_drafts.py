from functools import lru_cache
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import Database, Principal, get_audit_service, require_roles
from app.core.responses import success
from app.schemas.intake import IntakeDraftApproveRequest, IntakeDraftRejectRequest
from app.services.intake_drafts import IntakeDraftService

router = APIRouter(prefix="/intake-drafts", tags=["intake-drafts"])
IntakeActor = Annotated[Principal, Depends(require_roles("admin", "reviewer"))]


@lru_cache(maxsize=1)
def get_intake_draft_service() -> IntakeDraftService:
    return IntakeDraftService(get_audit_service())


IntakeService = Annotated[IntakeDraftService, Depends(get_intake_draft_service)]
DraftStatus = Literal["pending", "approved", "rejected", "superseded"]


@router.get("")
def list_intake_drafts(
    actor: IntakeActor,
    session: Database,
    service: IntakeService,
    status: DraftStatus | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    return success(service.list(session, status, page, page_size))


@router.get("/{draft_id}")
def get_intake_draft(
    draft_id: UUID,
    actor: IntakeActor,
    session: Database,
    service: IntakeService,
) -> Response:
    return success(service.get(session, str(draft_id)))


@router.post("/{draft_id}/approve")
def approve_intake_draft(
    draft_id: UUID,
    payload: IntakeDraftApproveRequest,
    actor: IntakeActor,
    session: Database,
    service: IntakeService,
) -> Response:
    data = service.approve(
        session,
        actor.user,
        str(draft_id),
        proposed_code=payload.proposed_code,
        proposed_name=payload.proposed_name,
        description=payload.description,
    )
    return success(data)


@router.post("/{draft_id}/reject")
def reject_intake_draft(
    draft_id: UUID,
    payload: IntakeDraftRejectRequest,
    actor: IntakeActor,
    session: Database,
    service: IntakeService,
) -> Response:
    return success(service.reject(session, actor.user, str(draft_id), payload.reason))

