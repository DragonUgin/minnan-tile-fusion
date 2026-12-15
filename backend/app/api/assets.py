from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from fastapi.responses import FileResponse

from app.api.deps import Authenticated, Database, get_asset_service, get_storage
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
    return FileResponse(
        storage.path_for(asset.storage_key),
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