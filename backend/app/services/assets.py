from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.errors import not_found
from app.core.security import isoformat
from app.models import Asset, AssetVersion, RecognitionTask, Sample, User
from app.storage.local import StoredBinary, StoredImage


class AssetService:
    def create_image(self, session: Session, actor: User, stored: StoredImage, kind: str = "original") -> Asset:
        asset = Asset(
            uploader_user_id=actor.id,
            storage_key=stored.storage_key,
            original_filename=stored.original_filename,
            media_type=stored.media_type,
            detected_format=stored.detected_format,
            byte_size=stored.byte_size,
            width=stored.width,
            height=stored.height,
            channels=stored.channels,
            color_mode=stored.color_mode,
            has_alpha=stored.has_alpha,
            sha256=stored.sha256,
            kind=kind,
            metadata_json=stored.metadata,
        )
        session.add(asset)
        session.flush()
        return asset

    def create_binary(
        self,
        session: Session,
        actor: User,
        stored: StoredBinary,
        kind: str,
        media_type: str,
        detected_format: str,
        metadata: dict[str, Any] | None = None,
    ) -> Asset:
        asset = Asset(
            uploader_user_id=actor.id,
            storage_key=stored.storage_key,
            original_filename=stored.original_filename,
            media_type=media_type,
            detected_format=detected_format,
            byte_size=stored.byte_size,
            channels=None,
            color_mode=None,
            has_alpha=False,
            sha256=stored.sha256,
            kind=kind,
            metadata_json=metadata or {},
        )
        session.add(asset)
        session.flush()
        return asset

    def authorized(self, session: Session, actor: User, asset_id: str) -> Asset:
        asset = session.get(Asset, asset_id)
        if asset is None or asset.status != "active":
            raise not_found("资产")
        if asset.kind == "export":
            from app.services.exports import ExportService

            return ExportService.authorize_export_asset(session, actor, asset)
        if actor.role == "admin":
            return asset
        if is_library_sample_asset(session, asset.id):
            # 库内参考样本的资产对所有已登录角色可读：图案列表与
            # /patterns/{id}/reference-image 本就对已登录角色开放，
            # 任务详情与候选卡片直接引用样本资产时不应再按任务归属 404。
            return asset
        task_scope = RecognitionTask.assignee_user_id == actor.id if actor.role == "reviewer" else RecognitionTask.owner_user_id == actor.id
        original = select(RecognitionTask.id).where(
            RecognitionTask.original_asset_id == asset.id, task_scope
        ).exists()
        version = (
            select(AssetVersion.id)
            .join(RecognitionTask, RecognitionTask.id == AssetVersion.task_id)
            .where(
                or_(
                    AssetVersion.base_asset_id == asset.id,
                    AssetVersion.derived_asset_id == asset.id,
                    AssetVersion.preview_asset_id == asset.id,
                ),
                task_scope,
            )
            .exists()
        )
        if session.scalar(select(or_(original, version))):
            return asset
        raise not_found("资产")


def is_library_sample_asset(session: Session, asset_id: str) -> bool:
    """资产是否被某个未删除的库内样本引用（即参考纹样资产）。

    只做“存在性”判断：引用它的样本是否挂在 active 图案上由样本治理层负责，
    这里不额外扩权到模型包、导出包等其它资产类别。
    """
    return (
        session.scalar(select(Sample.id).where(Sample.asset_id == asset_id, Sample.deleted_at.is_(None)).limit(1))
        is not None
    )


def asset_dict(asset: Asset) -> dict[str, Any]:
    return {
        "id": asset.id,
        "original_filename": asset.original_filename,
        "media_type": asset.media_type,
        "detected_format": asset.detected_format,
        "byte_size": asset.byte_size,
        "width": asset.width,
        "height": asset.height,
        "channels": asset.channels,
        "color_mode": asset.color_mode,
        "has_alpha": asset.has_alpha,
        "sha256": asset.sha256,
        "kind": asset.kind,
        "metadata": asset.metadata_json,
        "created_at": isoformat(asset.created_at),
    }