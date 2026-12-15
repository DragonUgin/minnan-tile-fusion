from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import Admin, Database, get_sample_service
from app.core.responses import operation_success, success
from app.schemas.samples import SampleLabelsRequest, SamplePatchRequest, SampleRejectRequest
from app.services.samples import SampleService

router = APIRouter(prefix="/samples", tags=["samples"])


@router.get("")
def list_samples(
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    pattern_id: UUID | None = None,
    physical_tile_id: str | None = Query(None, max_length=128),
    import_batch_id: UUID | None = None,
    split: Literal["train", "validation", "test"] | None = None,
    source: str | None = Query(None, max_length=32),
    label_status: str | None = Query(None, max_length=32),
    training_eligible: bool | None = None,
) -> Response:
    filters = {
        "pattern_id": str(pattern_id) if pattern_id else None,
        "physical_tile_id": physical_tile_id,
        "import_batch_id": str(import_batch_id) if import_batch_id else None,
        "split": split,
        "source": source,
        "label_status": label_status,
        "training_eligible": training_eligible,
    }
    return success(service.list(session, page, page_size, filters))


@router.get("/{sample_id}")
def get_sample(
    sample_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
) -> Response:
    return success(service.get(session, str(sample_id)))


@router.patch("/{sample_id}")
def patch_sample(
    sample_id: UUID,
    payload: SamplePatchRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
) -> Response:
    return success(service.patch(session, admin.user, str(sample_id), payload.model_dump(exclude_unset=True)))


@router.put("/{sample_id}/labels")
def put_labels(
    sample_id: UUID,
    payload: SampleLabelsRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    result = service.set_labels(session, admin.user, str(sample_id), payload.labels, idempotency_key)
    return operation_success(result)


@router.post("/{sample_id}/reject")
def reject_sample(
    sample_id: UUID,
    payload: SampleRejectRequest,
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
) -> Response:
    return success(service.reject(session, admin.user, str(sample_id), payload.reason))


@router.delete("/{sample_id}")
def delete_sample(
    sample_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[SampleService, Depends(get_sample_service)],
) -> Response:
    service.delete(session, admin.user, str(sample_id))
    return success({"deleted": True})