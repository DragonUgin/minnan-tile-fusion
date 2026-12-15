"""上传入口清洗接入测试：四角清洗 → 派生版本 → 识别输入哈希一致。"""
from __future__ import annotations

import json
import uuid

from app.db.session import SessionLocal
from app.models import Asset, AssetVersion, RecognitionAttempt, RecognitionTask
from conftest import unique_image
from sqlalchemy import select


def _quad() -> str:
    return json.dumps(
        [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]]
    )


def _upload(
    api, content: bytes, *, quad: str | None = None, clean_mode: str | None = None
):
    data: dict[str, str] = {}
    if quad is not None:
        data["quad"] = quad
    if clean_mode is not None:
        data["clean_mode"] = clean_mode
    return api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", content, "image/png")},
        data=data or None,
        headers={"Idempotency-Key": f"clean-{uuid.uuid4().hex}"},
    )


def _content(image_factory, published_model) -> bytes:
    label = published_model["labels"][0]
    return unique_image(image_factory(label, "normal"), seed=uuid.uuid4().hex)


def test_upload_with_quad_creates_cleaned_derived_version(
    api, image_factory, published_model
):
    response = _upload(api, _content(image_factory, published_model), quad=_quad())
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "REVIEW_QUEUED"

    task_id = data["task_id"]
    with SessionLocal() as session:
        versions = session.scalars(
            select(AssetVersion)
            .where(AssetVersion.task_id == task_id)
            .order_by(AssetVersion.version_no)
        ).all()
        assert [version.version_no for version in versions] == [1, 2]
        root, cleaned = versions
        assert cleaned.creation_reason == "clean"
        assert cleaned.parent_version_id == root.id
        assert cleaned.root_version_id == root.id

        operation = cleaned.operation_chain_json[0]
        assert operation["type"] == "perspective_rectify"
        assert operation["applied_by"] == "cleaning.v2"

        derived = session.get(Asset, cleaned.derived_asset_id)
        assert derived is not None
        assert derived.kind == "derived"
        assert derived.sha256 == cleaned.content_sha256
        assert derived.sha256 != root.content_sha256
        assert derived.width == derived.height
        assert operation["output_size"] == {
            "width": derived.width,
            "height": derived.height,
        }

        task = session.get(RecognitionTask, task_id)
        assert task is not None
        assert task.current_asset_version_id == cleaned.id
        attempt = session.get(RecognitionAttempt, task.current_attempt_id)
        assert attempt is not None
        assert attempt.input_asset_version_id == cleaned.id
        assert attempt.input_sha256 == cleaned.content_sha256
        cleaning = attempt.diagnostics_json["creation"]["cleaning"]
        assert cleaning["version"] == "cleaning.v2"
        assert cleaning["method"].startswith("v2_")
        assert len(cleaning["attempts"]) == 5
        assert cleaning["output_size"]["width"] == cleaning["output_size"]["height"]
        assert isinstance(cleaning["needs_review"], bool)


def test_upload_without_quad_keeps_single_version(api, image_factory, published_model):
    response = _upload(api, _content(image_factory, published_model))
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]
    with SessionLocal() as session:
        versions = session.scalars(
            select(AssetVersion).where(AssetVersion.task_id == task_id)
        ).all()
        assert len(versions) == 1
        assert versions[0].creation_reason == "original"


def test_upload_with_malformed_quad_is_rejected(api, image_factory, published_model):
    content = _content(image_factory, published_model)
    response = _upload(api, content, quad=json.dumps([[0.1, 0.1], [0.9, 0.1], [0.9, 0.9]]))
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "CLEANING_INVALID"


def test_upload_with_out_of_range_quad_is_rejected(
    api, image_factory, published_model
):
    content = _content(image_factory, published_model)
    quad = json.dumps([[0.05, 0.05], [1.2, 0.05], [0.95, 0.95], [0.05, 0.95]])
    response = _upload(api, content, quad=quad)
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "CLEANING_INVALID"

def test_clean_mode_none_skips_cleaning_even_with_quad(api, image_factory, published_model):
    response = _upload(
        api,
        _content(image_factory, published_model),
        quad=_quad(),
        clean_mode="none",
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]
    with SessionLocal() as session:
        versions = session.scalars(
            select(AssetVersion).where(AssetVersion.task_id == task_id)
        ).all()
        assert len(versions) == 1
        assert versions[0].creation_reason == "original"


def test_clean_mode_auto_starts_pending_cleaning(api, image_factory, published_model):
    response = _upload(
        api, _content(image_factory, published_model), clean_mode="auto"
    )
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "UPLOADED"
    assert data["clean_status"] == "pending"
    assert data["attempt_id"] is None


def test_clean_mode_manual_requires_quad(api, image_factory, published_model):
    response = _upload(
        api, _content(image_factory, published_model), clean_mode="manual"
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "CLEANING_INVALID"


def test_clean_mode_invalid_is_rejected(api, image_factory, published_model):
    response = _upload(
        api, _content(image_factory, published_model), clean_mode="unknown"
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "CLEANING_INVALID"