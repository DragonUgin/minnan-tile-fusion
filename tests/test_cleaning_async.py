"""auto 清洗异步链路测试：上传立即返回，后台清洗后进入识别。"""

from __future__ import annotations

import time
import uuid

import app.cleaning.locate as locate_module
from app.cleaning.locate import CleaningNeedsVlm
from app.db.session import SessionLocal
from app.models import AssetVersion, CleaningJob
from conftest import unique_image
from sqlalchemy import select


def _quad() -> list[list[float]]:
    return [[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]]


def _located() -> dict:
    quad = [[10.0, 10.0], [182.0, 10.0], [182.0, 182.0], [10.0, 182.0]]
    return {
        "quad": quad,
        "snapped_quad": quad,
        "select_score": 0.6,
        "select_key": 0.6,
        "aspect": 1.0,
        "edge_support": 0.7,
        "residue": 0.01,
        "missing_sides": 0,
        "confidence": 0.9,
        "complete": True,
        "note": "mock",
        "model": "mock-model",
        "method": "vlm_locate+cv_snap",
        "candidates": [{"quad": quad, "confidence": 0.9}],
    }


def _content(image_factory, published_model) -> bytes:
    label = published_model["labels"][0]
    return unique_image(image_factory(label, "normal"), seed=uuid.uuid4().hex)


def _upload_auto(api, content: bytes):
    return api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", content, "image/png")},
        data={"clean_mode": "auto"},
        headers={"Idempotency-Key": f"auto-{uuid.uuid4().hex}"},
    )


def _wait(api, task_id: str, predicate, timeout: float = 30.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = api.get("user", f"/api/v1/tasks/{task_id}")
        assert response.status_code == 200, response.text
        last = response.json()["data"]
        if predicate(last):
            return last
        time.sleep(0.2)
    raise AssertionError(f"等待超时，最后状态: {last}")


def test_auto_clean_background_success(api, image_factory, published_model, monkeypatch):
    monkeypatch.setattr(locate_module, "locate_quad", lambda *args, **kwargs: _located())
    response = _upload_auto(api, _content(image_factory, published_model))
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "UPLOADED"
    assert data["clean_status"] == "pending"
    task_id = data["task_id"]

    final = _wait(
        api,
        task_id,
        lambda item: item.get("clean_status") == "succeeded"
        and item.get("status") == "REVIEW_QUEUED",
    )
    assert final["clean_status"] == "succeeded"
    assert final["status"] == "REVIEW_QUEUED"
    with SessionLocal() as session:
        versions = session.scalars(
            select(AssetVersion)
            .where(AssetVersion.task_id == task_id)
            .order_by(AssetVersion.version_no)
        ).all()
        assert [version.version_no for version in versions] == [1, 2]
        job = session.scalar(select(CleaningJob).where(CleaningJob.task_id == task_id))
        assert job is not None
        assert job.status == "succeeded"
        assert job.mode == "auto"


def test_auto_clean_background_needs_vlm(api, image_factory, published_model, monkeypatch):
    def fail(*args, **kwargs):
        raise CleaningNeedsVlm("needs_vlm: no key")

    monkeypatch.setattr(locate_module, "locate_quad", fail)
    response = _upload_auto(api, _content(image_factory, published_model))
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]
    final = _wait(api, task_id, lambda item: item.get("clean_status") == "needs_review")
    assert final["status"] == "UPLOADED"
    assert final["current_attempt_id"] is None