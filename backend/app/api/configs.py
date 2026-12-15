from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response

from app.api.deps import Admin, Database, get_config_service
from app.core.responses import operation_success, success
from app.schemas.configs import ConfigCreateRequest, ConfigPatchRequest
from app.services.configs import ConfigService

router = APIRouter(prefix="/configs", tags=["configs"])


@router.get("")
def list_configs(
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Literal["draft", "validated", "published", "retired"] | None = None,
) -> Response:
    return success(service.list(session, page, page_size, status))


@router.post("")
def create_config(
    payload: ConfigCreateRequest,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.create(session, admin.user, payload.name, payload.version, payload.config, idempotency_key))


@router.get("/{config_id}")
def get_config(
    config_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
) -> Response:
    return success(service.get(session, str(config_id)))


@router.patch("/{config_id}")
def patch_config(
    config_id: UUID,
    payload: ConfigPatchRequest,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.patch(session, admin.user, str(config_id), payload.config, idempotency_key))


@router.post("/{config_id}/validate")
def validate_config(
    config_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.validate(session, admin.user, str(config_id), idempotency_key))


@router.post("/{config_id}/publish")
def publish_config(
    config_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.publish(session, admin.user, str(config_id), idempotency_key))


@router.post("/{config_id}/retire")
def retire_config(
    config_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[ConfigService, Depends(get_config_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    return operation_success(service.retire(session, admin.user, str(config_id), idempotency_key))