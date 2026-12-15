from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response

from app.api.deps import (
    Admin,
    Authenticated,
    Database,
    get_audit_service,
    get_settings,
)
from app.core.errors import AppError
from app.core.responses import success
from app.schemas.tasks import TaskLockRequest
from app.services.external_reviews import ExternalReviewJobService

router = APIRouter()

_MAX_CALLBACK_BODY_BYTES = 1024 * 1024


@lru_cache(maxsize=1)
def get_external_review_service() -> ExternalReviewJobService:
    return ExternalReviewJobService(get_settings(), get_audit_service())


ExternalReviewService = Annotated[
    ExternalReviewJobService, Depends(get_external_review_service)
]
IdempotencyHeader = Annotated[str, Header(..., alias="Idempotency-Key")]


@router.post("/tasks/{task_id}/external-review-jobs")
async def submit_external_review_job(
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: ExternalReviewService,
    idempotency_key: IdempotencyHeader,
) -> Response:
    data = await service.submit(session, actor.user, str(task_id), idempotency_key)
    headers = {"Idempotent-Replay": "true"} if data.get("idempotent_replay") else None
    return success(data, 202, headers)


@router.get("/external-review-jobs/{job_id}")
def get_external_review_job(
    job_id: UUID,
    actor: Authenticated,
    session: Database,
    service: ExternalReviewService,
) -> Response:
    return success(service.get(session, actor.user, str(job_id)))


@router.post("/external-review-jobs/{job_id}/cancel")
async def cancel_external_review_job(
    job_id: UUID,
    payload: TaskLockRequest,
    actor: Admin,
    session: Database,
    service: ExternalReviewService,
) -> Response:
    data = await service.cancel(
        session, actor.user, str(job_id), payload.expected_lock_version
    )
    return success(data)


async def _read_callback_body(request: Request) -> bytes:
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > _MAX_CALLBACK_BODY_BYTES:
            raise AppError(
                413,
                "EXTERNAL_REVIEW_PAYLOAD_TOO_LARGE",
                "外部复核回调body超过1MiB限制",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/integrations/review-jobs/{job_id}/callback")
async def external_review_callback(
    job_id: UUID,
    request: Request,
    session: Database,
    service: ExternalReviewService,
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    service.authenticate_callback(authorization)
    raw_body = await _read_callback_body(request)
    return success(service.callback(session, str(job_id), raw_body))