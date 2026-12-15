"""CleaningJob 落库与清洗详情接口测试。"""

from __future__ import annotations

import json
import time
import uuid

from app.db.session import SessionLocal
from app.models import AssetVersion, CleaningJob, RecognitionTask
from conftest import unique_image
from sqlalchemy import select


def _quad() -> str:
    return json.dumps([[0.05, 0.05], [0.95, 0.05], [0.95, 0.95], [0.05, 0.95]])


def _content(image_factory, published_model) -> bytes:
    label = published_model["labels"][0]
    return unique_image(image_factory(label, "normal"), seed=uuid.uuid4().hex)


def test_manual_upload_records_cleaning_job_and_api_returns_it(
    api, image_factory, published_model
):
    response = api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", _content(image_factory, published_model), "image/png")},
        data={"quad": _quad()},
        headers={"Idempotency-Key": f"job-{uuid.uuid4().hex}"},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]

    with SessionLocal() as session:
        job = session.scalar(select(CleaningJob).where(CleaningJob.task_id == task_id))
        assert job is not None
        assert job.status == "succeeded"
        assert job.mode == "manual"
        assert job.output_asset_id
        assert job.method is not None and job.method.startswith("v2_")
        assert job.trace_json
        assert job.trace_json["schema_version"] == "clean.trace.v1"
        task = session.get(RecognitionTask, task_id)
        assert task is not None
        assert task.current_cleaning_job_id == job.id

    detail = api.get("user", f"/api/v1/tasks/{task_id}/cleaning")
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["job_id"]
    assert data["status"] == "succeeded"
    assert data["mode"] == "manual"
    assert data["qc"]["border_residue_mean"] is not None

def test_manual_then_auto_retry_creates_third_version_and_second_job(
    api, image_factory, published_model, monkeypatch
):
    import app.cleaning.locate as locate_module

    def located(*args, **kwargs):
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

    monkeypatch.setattr(locate_module, "locate_quad", located)
    response = api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", _content(image_factory, published_model), "image/png")},
        data={"quad": _quad()},
        headers={"Idempotency-Key": f"retry-{uuid.uuid4().hex}"},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]

    retry = api.post(
        "user",
        f"/api/v1/tasks/{task_id}/cleaning/retry",
        data={"clean_mode": "auto"},
    )
    assert retry.status_code == 202, retry.text

    deadline = time.time() + 30
    final = None
    while time.time() < deadline:
        item = api.get("user", f"/api/v1/tasks/{task_id}")
        assert item.status_code == 200, item.text
        final = item.json()["data"]
        if final.get("clean_status") == "succeeded" and final.get("status") == "REVIEW_QUEUED":
            break
        time.sleep(0.2)
    assert final is not None
    assert final["clean_status"] == "succeeded", (
        final.get("clean_status"),
        final.get("last_error_code"),
        final.get("error_code"),
    )
    with SessionLocal() as session:
        versions = session.scalars(
            select(AssetVersion)
            .where(AssetVersion.task_id == task_id)
            .order_by(AssetVersion.version_no)
        ).all()
        assert [version.version_no for version in versions] == [1, 2, 3]
        jobs = session.scalars(
            select(CleaningJob)
            .where(CleaningJob.task_id == task_id)
            .order_by(CleaningJob.created_at)
        ).all()
        assert len(jobs) == 2
        assert [job.mode for job in jobs] == ["manual", "auto"]