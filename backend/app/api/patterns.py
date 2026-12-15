from typing import Annotated, Literal
import hashlib
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse
from sqlalchemy import select

from app.api.deps import (
    Admin,
    Authenticated,
    Database,
    get_pattern_service,
    get_storage,
)
from app.core.errors import AppError, not_found
from app.core.responses import success
from app.models import LibraryItem, Pattern
from app.schemas.patterns import AliasCreateRequest, PatternCreateRequest, PatternPatchRequest
from app.services import library as library_service
from app.services.patterns import PatternService, reference_sample_for_pattern
from app.storage.local import LocalStorage

router = APIRouter(tags=["patterns"])


@router.get("/patterns")
def list_patterns(
    principal: Authenticated,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    query: str | None = Query(None, max_length=128),
    status: Literal["active", "inactive"] | None = None,
) -> Response:
    """花砖库列表：普通用户只读、仅见启用纹样；管理员/复核员可见全部状态。"""
    return success(
        service.list(
            session,
            page,
            page_size,
            query,
            status,
            only_active=principal.user.role == "user",
        )
    )


@router.post("/patterns")
def create_pattern(
    payload: PatternCreateRequest,
    admin: Admin,
    session: Database,
    service: Annotated[PatternService, Depends(get_pattern_service)],
) -> Response:
    return success(
        service.create(
            session,
            admin.user,
            payload.code,
            payload.name,
            payload.description,
            parent_pattern_id=payload.parent_pattern_id,
            color_variant=payload.color_variant,
        ),
        201,
    )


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
    pattern = session.get(Pattern, str(pattern_id))
    if pattern is None or pattern.deleted_at is not None or pattern.status != "active":
        raise not_found("图案")
    sample = reference_sample_for_pattern(session, pattern.id)
    if sample is not None and storage.path_for(sample[1].storage_key).is_file():
        asset = sample[1]
        path = storage.path_for(asset.storage_key)
        media_type = asset.media_type
        size = asset.byte_size
        digest = asset.sha256
    else:
        # 识别样本里没有（或文件缺失）时，用花砖库里该款色的基准图——生产线新登记的款色只有这一张。
        item = session.execute(
            select(LibraryItem)
            .where(LibraryItem.pattern_id == pattern.id)
            .order_by(LibraryItem.is_base.desc(), LibraryItem.created_at)
            .limit(1)
        ).scalar_one_or_none()
        if item is None:
            raise AppError(404, "REFERENCE_IMAGE_NOT_FOUND", "参考图不存在")
        path = library_service.image_path(storage, session, item)
        if path is None or not path.is_file():
            raise AppError(404, "REFERENCE_IMAGE_NOT_FOUND", "参考图不存在")
        media_type = "image/webp" if path.suffix.lower() == ".webp" else "image/jpeg"
        size = path.stat().st_size
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    code = pattern.code
    filename = f"pattern-{code}-reference{path.suffix.lower() or '.png'}"
    return FileResponse(
        path,
        media_type=media_type,
        filename=filename,
        content_disposition_type="inline",
        headers={
            "Cache-Control": "private, max-age=0, must-revalidate",
            "Content-Length": str(size),
            "X-Content-SHA256": digest,
            "ETag": f'"{digest}"',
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