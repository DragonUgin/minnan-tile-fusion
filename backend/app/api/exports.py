from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Response
from fastapi.responses import FileResponse

from app.api.deps import (
    Authenticated,
    Database,
    get_asset_service,
    get_audit_service,
    get_storage,
)
from app.core.responses import operation_success, success
from app.schemas.exports import ExportCreateRequest
from app.services.exports import ExportService

router = APIRouter(prefix="/exports", tags=["exports"])


@lru_cache(maxsize=1)
def get_export_service() -> ExportService:
    return ExportService(get_storage(), get_asset_service(), get_audit_service())


@router.post("")
def create_export(
    payload: ExportCreateRequest,
    principal: Authenticated,
    session: Database,
    service: Annotated[ExportService, Depends(get_export_service)],
    idempotency_key: Annotated[str, Header(alias="Idempotency-Key")],
) -> Response:
    result = service.create(session, principal.user, payload, idempotency_key)
    return operation_success(result)


@router.get("/{export_id}")
def get_export(
    export_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[ExportService, Depends(get_export_service)],
) -> Response:
    return success(service.get(session, principal.user, str(export_id)))


@router.get("/{export_id}/content")
def get_export_content(
    export_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[ExportService, Depends(get_export_service)],
) -> FileResponse:
    content = service.content(session, principal.user, str(export_id))
    return FileResponse(
        content.path,
        media_type=content.media_type,
        filename=content.filename,
        headers={
            "Content-Length": str(content.byte_size),
            "X-Content-SHA256": content.sha256,
            "ETag": f'"{content.sha256}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.delete("/{export_id}")
def delete_export(
    export_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[ExportService, Depends(get_export_service)],
) -> Response:
    return success(service.delete(session, principal.user, str(export_id)))