from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Header, Query, Response, UploadFile

from app.api.deps import Admin, Database, get_model_build_service, get_model_service
from app.core.responses import operation_success, success
from app.schemas.models import ModelBuildRequest, ModelRollbackRequest
from app.services.model_build import ModelBuildService
from app.services.models import ModelService

router = APIRouter(prefix="/models", tags=["models"])


@router.get("")
def list_models(
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Literal["draft", "building", "validated", "published", "failed", "retired"] | None = None,
    data_origin: Literal["synthetic", "real", "mixed"] | None = None,
) -> Response:
    return success(service.list(session, page, page_size, status, data_origin))


@router.post("/build")
def build_model(
    payload: ModelBuildRequest,
    admin: Admin,
    session: Database,
    service: Annotated[ModelBuildService, Depends(get_model_build_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.build(session, admin.user, payload, idempotency_key))


@router.post("/import")
def import_model(
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
    manifest: UploadFile = File(...),
    artifact: UploadFile = File(...),
) -> Response:
    return operation_success(
        service.import_package(
            session, admin.user, manifest.file, artifact.file, artifact.filename, idempotency_key
        )
    )


@router.get("/current")
def current_model(
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
) -> Response:
    return success(service.current(session))


@router.get("/{model_id}")
def get_model(
    model_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
) -> Response:
    return success(service.get(session, str(model_id)))


@router.post("/{model_id}/validate")
def validate_model(
    model_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.validate(session, admin.user, str(model_id), idempotency_key))


@router.post("/{model_id}/publish")
def publish_model(
    model_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.publish(session, admin.user, str(model_id), idempotency_key))


@router.post("/{model_id}/retire")
def retire_model(
    model_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.retire(session, admin.user, str(model_id), idempotency_key))


@router.post("/rollback")
def rollback_model(
    payload: ModelRollbackRequest,
    admin: Admin,
    session: Database,
    service: Annotated[ModelService, Depends(get_model_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.rollback(session, admin.user, str(payload.model_id), idempotency_key))