from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse

from app.api.deps import (
    Admin,
    Authenticated,
    Database,
    PatternReader,
    get_pattern_service,
    get_storage,
)
from app.core.errors import AppError
from app.core.responses import success
from app.models import Pattern
from app.schemas.patterns import AliasCreateRequest, PatternCreateRequest, PatternPatchRequest
from app.services.patterns import PatternService
from app.storage.local import LocalStorage

router = APIRouter(tags=["patterns"])


@router.get("/patterns")
def list_patterns(
    principal: PatternReader,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    query: str | None = Query(None, max_length=128),
    status: Literal["active", "inactive"] | None = None,
) -> Response:
    return success(service.list(session, page, page_size, query, status))


@router.post("/patterns")
def create_pattern(
    payload: PatternCreateRequest,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    return success(service.create(session, admin.user, payload.code, payload.name, payload.description), 201)


@router.get("/patterns/{pattern_id}")
def get_pattern(
    pattern_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    return success(service.get(session, principal.user, str(pattern_id)))


@router.get("/patterns/{pattern_id}/reference-image")
def get_reference_image(
    pattern_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
    storage: Annotated[LocalStorage, Depends(get_storage)],
) -> FileResponse:
    sample, asset = service.reference_image(session, str(pattern_id))
    path = storage.path_for(asset.storage_key)
    if not path.is_file():
        raise AppError(404, "REFERENCE_IMAGE_NOT_FOUND", "参考图不存在")
    path_pattern = session.get(Pattern, str(pattern_id))
    code = path_pattern.code if path_pattern is not None else str(pattern_id)
    filename = LocalStorage.safe_filename(asset.original_filename)
    if not filename or filename == "upload":
        filename = f"pattern-{code}-reference.png"
    return FileResponse(
        path,
        media_type=asset.media_type,
        filename=filename,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, max-age=0, must-revalidate",
            "Content-Length": str(asset.byte_size),
            "X-Content-SHA256": asset.sha256,
            "ETag": f'"{asset.sha256}"',
        },
    )


@router.patch("/patterns/{pattern_id}")
def patch_pattern(
    pattern_id: UUID,
    payload: PatternPatchRequest,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    return success(service.patch(session, admin.user, str(pattern_id), payload.model_dump(exclude_unset=True)))


@router.delete("/patterns/{pattern_id}")
def delete_pattern(
    pattern_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    service.delete(session, admin.user, str(pattern_id))
    return success({"deleted": True})


@router.get("/patterns/{pattern_id}/aliases")
def list_aliases(
    pattern_id: UUID,
    principal: Authenticated,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    return success(service.list_aliases(session, principal.user, str(pattern_id), page, page_size))


@router.post("/patterns/{pattern_id}/aliases")
def create_alias(
    pattern_id: UUID,
    payload: AliasCreateRequest,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    return success(service.create_alias(session, admin.user, str(pattern_id), payload.alias, payload.source), 201)


@router.delete("/pattern-aliases/{alias_id}")
def delete_alias(
    alias_id: UUID,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    service.delete_alias(session, admin.user, str(alias_id))
    return success({"deleted": True})