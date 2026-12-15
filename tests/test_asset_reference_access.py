"""库内参考样本资产的读取授权。

任务详情「数据库参考纹样」与候选卡片直接引用样本资产的
``/api/v1/assets/{asset_id}/content``；该资产不属于任何任务，若仍按任务归属
鉴权，普通用户会拿到 404，界面表现为「参考图未能载入」。
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import delete, select

from app.core.errors import AppError
from app.models import Asset, Sample, User
from app.services.assets import AssetService


def _asset(seed: str, *, kind: str = "original") -> Asset:
    return Asset(
        id=str(uuid.uuid4()),
        storage_key=f"assets/original/{uuid.uuid4().hex}.png",
        original_filename=f"{seed}.png",
        media_type="image/png",
        detected_format="png",
        byte_size=1024,
        sha256=(seed * 64)[:64],
        kind=kind,
        status="active",
    )


def _sample(asset: Asset) -> Sample:
    return Sample(
        id=str(uuid.uuid4()),
        asset_id=asset.id,
        physical_tile_id="999-1-001-01-1",
        split="train",
        source="test",
        data_origin="real",
        relative_path=f"款999/{asset.id}.png",
        sha256=asset.sha256,
        label_status="confirmed",
        training_eligible=True,
        governance_json={"reference_image": True},
    )


@pytest.fixture()
def reference_and_private_assets(_migrated_database: None):
    """一个挂在库内样本上的资产 + 一个不与任何样本关联的普通资产。"""
    from app.db.session import SessionLocal

    library_asset = _asset("a")
    private_asset = _asset("b")
    sample = _sample(library_asset)
    with SessionLocal() as session, session.begin():
        session.add_all([library_asset, private_asset, sample])
    try:
        yield library_asset, private_asset
    finally:
        with SessionLocal() as session, session.begin():
            session.execute(delete(Sample).where(Sample.id == sample.id))
            session.execute(delete(Asset).where(Asset.id.in_([library_asset.id, private_asset.id])))


@pytest.mark.parametrize("role", ["user", "reviewer", "manager"])
def test_library_sample_asset_readable_by_authenticated_roles(
    accounts, reference_and_private_assets, role
) -> None:
    from app.db.session import SessionLocal

    library_asset, _private_asset = reference_and_private_assets
    with SessionLocal() as session:
        actor = session.scalar(select(User).where(User.username == accounts[role]["username"]))
        assert actor is not None
        resolved = AssetService().authorized(session, actor, library_asset.id)
    assert resolved.id == library_asset.id


def test_unrelated_asset_still_hidden_from_plain_user(accounts, reference_and_private_assets) -> None:
    from app.db.session import SessionLocal

    _library_asset, private_asset = reference_and_private_assets
    with SessionLocal() as session:
        actor = session.scalar(select(User).where(User.username == accounts["user"]["username"]))
        assert actor is not None
        with pytest.raises(AppError) as excinfo:
            AssetService().authorized(session, actor, private_asset.id)
    assert excinfo.value.status_code == 404
    assert excinfo.value.code == "RESOURCE_NOT_FOUND"
