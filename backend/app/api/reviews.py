"""人工复核 API；所有写操作统一使用幂等请求头。"""
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import (
    Database,
    Principal,
    get_asset_service,
    get_audit_service,
    get_idempotency_service,
    get_settings,
    get_storage,
    require_roles,
)
from app.core.responses import operation_success, success
from app.schemas.tasks import (
    MAX_PAGE,
    MAX_PAGE_SIZE,
    ReviewConfirmRequest,
    ReviewPerspectiveSuggestionsRequest,
    ReviewPreviewRequest,
    ReviewUndoRedoRequest,
    ReviewVersionCreateRequest,
    TaskLockRequest,
)
from app.services.reviews import ReviewService

router = APIRouter()
ReviewActor = Annotated[Principal, Depends(require_roles("admin", "reviewer"))]


@lru_cache(maxsize=1)
def get_review_service() -> ReviewService:
    return ReviewService(
        get_settings(),
        get_storage(),
        get_audit_service(),
        get_idempotency_service(),
        get_asset_service(),
    )


ReviewServiceDependency = Annotated[ReviewService, Depends(get_review_service)]
IdempotencyHeader = Annotated[str, Header(..., alias="Idempotency-Key")]


@router.get("/review-queue")
def review_queue(
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    page_size: int = Query(default=20, ge=1, le=MAX_PAGE_SIZE),
) -> Response:
    return success(service.review_queue(session, actor.user, page, page_size))


@router.post("/tasks/{task_id}/start")
def start_review(
    task_id: UUID,
    payload: TaskLockRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.start(
            session,
            actor.user,
            str(task_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.get("/tasks/{task_id}/work-package")
def review_work_package(
    task_id: UUID,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
) -> Response:
    return success(service.work_package(session, actor.user, str(task_id)))


@router.post("/tasks/{task_id}/versions")
def create_review_version(
    task_id: UUID,
    payload: ReviewVersionCreateRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.create_version(
            session,
            actor.user,
            str(task_id),
            str(payload.base_version_id),
            payload.operations,
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/tasks/{task_id}/previews")
def preview_review_version(
    task_id: UUID,
    payload: ReviewPreviewRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.preview(
            session,
            actor.user,
            str(task_id),
            str(payload.base_version_id),
            payload.operations,
            idempotency_key,
        )
    )


@router.post("/tasks/{task_id}/perspective-suggestions")
def perspective_suggestions(
    task_id: UUID,
    payload: ReviewPerspectiveSuggestionsRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return success(
        service.perspective_suggestions(
            session,
            actor.user,
            str(task_id),
            str(payload.asset_version_id),
        )
    )


@router.post("/tasks/{task_id}/undo")
def undo_review_version(
    task_id: UUID,
    payload: ReviewUndoRedoRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.undo(
            session,
            actor.user,
            str(task_id),
            str(payload.target_version_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/tasks/{task_id}/redo")
def redo_review_version(
    task_id: UUID,
    payload: ReviewUndoRedoRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.redo(
            session,
            actor.user,
            str(task_id),
            str(payload.target_version_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/tasks/{task_id}/confirm")
def confirm_review(
    task_id: UUID,
    payload: ReviewConfirmRequest,
    actor: ReviewActor,
    session: Database,
    service: ReviewServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.confirm(
            session,
            actor.user,
            str(task_id),
            payload.outcome,
            str(payload.pattern_id) if payload.pattern_id is not None else None,
            payload.reason,
            payload.expected_lock_version,
            str(payload.asset_version_id),
            str(payload.parent_attempt_id),
            payload.add_to_sample,
            idempotency_key,
        )
    )


__all__ = ["router", "get_review_service"]