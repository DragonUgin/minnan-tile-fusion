from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from fastapi.responses import FileResponse

from app.api.deps import Authenticated, Database, get_asset_service, get_storage
from app.core.errors import AppError
from app.services.assets import AssetService
from app.storage.local import LocalStorage

router = APIRouter(prefix="/assets", tags=["assets"])


@router.get("/{asset_id}/content")
def get_content(
    asset_id: UUID,
    principal: Authenticated,
    session: Database,
    assets: Annotated[AssetService, Depends(get_asset_service)],
    storage: Annotated[LocalStorage, Depends(get_storage)],
) -> FileResponse:
    asset = assets.authorized(session, principal.user, str(asset_id))
    path = storage.path_for(asset.storage_key)
    if not path.is_file():
        # 库里有记录但磁盘文件缺失：给出明确的 404，而不是 FileResponse 的内部错误。
        raise AppError(404, "ASSET_FILE_MISSING", "原图文件不存在")
    return FileResponse(
        path,
        media_type=asset.media_type,
        headers={
            "Content-Length": str(asset.byte_size),
            "X-Content-SHA256": asset.sha256,
            "ETag": f'"{asset.sha256}"',
            "Cache-Control": "private, no-store",
        },
    )


@router.head("/{asset_id}/content")
def head_content(
    asset_id: UUID,
    principal: Authenticated,
    session: Database,
    assets: Annotated[AssetService, Depends(get_asset_service)],
) -> Response:
    asset = assets.authorized(session, principal.user, str(asset_id))
    return Response(
        status_code=200,
        media_type=asset.media_type,
        headers={
            "Content-Length": str(asset.byte_size),
            "X-Content-SHA256": asset.sha256,
            "ETag": f'"{asset.sha256}"',
            "Cache-Control": "private, no-store",
        },
    )