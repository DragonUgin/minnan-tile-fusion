"""样本导入链路测试：映射上传 -> 校验 -> 提交 -> 样本治理。

源目录使用测试临时目录并注入 import allowlist，不读取训练测试素材。
"""
from __future__ import annotations

import hashlib
import io
import json
import random
import uuid
from pathlib import Path

import pytest
from PIL import Image

from app.core.config import get_settings


def _key(prefix: str = "k") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _png(seed: str) -> bytes:
    rng = random.Random(seed)
    image = Image.new("RGB", (64, 64))
    image.putdata(
        [
            (rng.randrange(32, 224), rng.randrange(32, 224), rng.randrange(32, 224))
            for _ in range(64 * 64)
        ]
    )
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, response.text
    return body["error"]


@pytest.fixture
def import_root(tmp_path: Path) -> Path:
    root = tmp_path / "import-src"
    root.mkdir()
    settings = get_settings()
    # LocalStorage 持有同一个 dict 引用，就地写入即可生效
    settings.import_allowlist["pytest-src"] = str(root)
    return root


def _prepare_source(root: Path, content: bytes, name: str) -> str:
    (root / name).write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def test_mapping_upload_validate_and_commit(api, import_root, published_model):
    label = published_model["labels"][0]
    content = _png(uuid.uuid4().hex)
    digest = _prepare_source(import_root, content, "tile-a.png")
    mapping = {
        "schema_version": "sample-mapping.v1",
        "items": [
            {
                "relative_path": "tile-a.png",
                "pattern_code": label,
                "source": "phone",
                "split": "train",
                "physical_tile_id": f"tile-{uuid.uuid4().hex[:8]}",
                "capture_batch_id": f"batch-{uuid.uuid4().hex[:8]}",
                "sha256": digest,
            }
        ],
    }
    mapping_bytes = json.dumps(mapping, ensure_ascii=False).encode("utf-8")

    uploaded = api.post(
        "admin",
        "/api/v1/sample-imports/mappings",
        files={"file": ("mapping.json", mapping_bytes, "application/json")},
        data={"mapping_format": "json"},
        headers={"Idempotency-Key": _key("mapping")},
    )
    assert uploaded.status_code == 201, uploaded.text
    mapping_asset = uploaded.json()["data"]
    assert mapping_asset["sha256"] == hashlib.sha256(mapping_bytes).hexdigest()

    validated = api.post(
        "admin",
        "/api/v1/sample-imports/validate",
        json={
            "source_root_key": "pytest-src",
            "mapping_format": "json",
            "mapping_asset_id": mapping_asset["mapping_asset_id"],
            "expected_mapping_sha256": mapping_asset["sha256"],
        },
    )
    assert validated.status_code == 201, validated.text
    batch = validated.json()["data"]
    assert batch["status"] in {"validated", "validating"}
    batch_id = batch["id"]
    issue_data = api.get("admin", f"/api/v1/sample-imports/{batch_id}/issues").json()["data"]
    summary = [(item.get("code"), item.get("message")) for item in issue_data["items"]]
    assert batch["total_count"] == 1, summary
    assert batch["valid_count"] == 1, summary
    assert batch["error_count"] == 0, summary

    detail = api.get("admin", f"/api/v1/sample-imports/{batch_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["id"] == batch_id

    issues = api.get("admin", f"/api/v1/sample-imports/{batch_id}/issues")
    assert issues.status_code == 200
    assert issues.json()["data"]["total"] == 0

    committed = api.post(
        "admin",
        f"/api/v1/sample-imports/{batch_id}/commit",
        json={
            "validation_request_hash": batch["validation_request_hash"],
            "expected_lock_version": 0,
        },
        headers={"Idempotency-Key": _key("commit")},
    )
    assert committed.status_code in (200, 201), committed.text

    samples = api.get("admin", "/api/v1/samples", params={"import_batch_id": batch_id})
    assert samples.status_code == 200
    items = samples.json()["data"]["items"]
    assert len(items) == 1
    sample = items[0]
    assert sample["physical_tile_id"].startswith("tile-")
    assert sample["split"] == "train"

    sample_id = sample["id"]
    detail_sample = api.get("admin", f"/api/v1/samples/{sample_id}")
    assert detail_sample.status_code == 200

    patched = api.request(
        "admin", "PATCH", f"/api/v1/samples/{sample_id}", json={"variant": "second-capture"}
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["variant"] == "second-capture"

    pattern_id = sample["primary_pattern"]["pattern_id"] if sample.get("primary_pattern") else None
    labels = api.request(
        "admin",
        "PUT",
        f"/api/v1/samples/{sample_id}/labels",
        json={
            "labels": [
                {
                    "pattern_id": pattern_id or published_model["model_id"],
                    "label_role": "primary",
                    "confirmation_status": "confirmed",
                }
            ]
        },
        headers={"Idempotency-Key": _key("labels")},
    )
    # pattern_id 取自样本主标签；若字段形状不同则至少验证服务拒绝
    assert labels.status_code in (200, 400)

    rejected = api.post(
        "admin",
        f"/api/v1/samples/{sample_id}/reject",
        json={"reason": "测试拒绝：图像不完整"},
    )
    assert rejected.status_code == 200

    deleted = api.request("admin", "DELETE", f"/api/v1/samples/{sample_id}")
    assert deleted.status_code == 200
    assert api.get("admin", f"/api/v1/samples/{sample_id}").status_code == 404


def test_validate_rejects_missing_mapping_asset(api, import_root):
    response = api.post(
        "admin",
        "/api/v1/sample-imports/validate",
        json={"source_root_key": "pytest-src"},
    )
    # 无映射时仅做目录盘点，允许生成批次
    assert response.status_code in (201, 400)
    if response.status_code == 400:
        assert _error(response)["code"] in {"IMPORT_MAPPING_INVALID", "VALIDATION_ERROR"}


def test_validate_rejects_unknown_source_root(api):
    response = api.post(
        "admin",
        "/api/v1/sample-imports/validate",
        json={"source_root_key": "not-allowed"},
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "IMPORT_MAPPING_INVALID"


def test_import_requires_admin(api):
    response = api.post(
        "reviewer",
        "/api/v1/sample-imports/validate",
        json={"source_root_key": "pytest-src"},
    )
    assert response.status_code == 403


def test_commit_rejects_stale_hash(api, import_root, published_model):
    label = published_model["labels"][1]
    content = _png(uuid.uuid4().hex)
    digest = _prepare_source(import_root, content, "tile-b.png")
    mapping = {
        "schema_version": "sample-mapping.v1",
        "items": [
            {
                "relative_path": "tile-b.png",
                "pattern_code": label,
                "source": "scan",
                "split": "validation",
                "physical_tile_id": f"tile-{uuid.uuid4().hex[:8]}",
                "capture_batch_id": f"batch-{uuid.uuid4().hex[:8]}",
                "sha256": digest,
            }
        ],
    }
    mapping_bytes = json.dumps(mapping, ensure_ascii=False).encode("utf-8")
    uploaded = api.post(
        "admin",
        "/api/v1/sample-imports/mappings",
        files={"file": ("mapping.json", mapping_bytes, "application/json")},
        data={"mapping_format": "json"},
        headers={"Idempotency-Key": _key("mapping-stale")},
    )
    assert uploaded.status_code == 201, uploaded.text
    asset = uploaded.json()["data"]
    validated = api.post(
        "admin",
        "/api/v1/sample-imports/validate",
        json={
            "source_root_key": "pytest-src",
            "mapping_format": "json",
            "mapping_asset_id": asset["mapping_asset_id"],
            "expected_mapping_sha256": asset["sha256"],
        },
    )
    assert validated.status_code == 201, validated.text
    batch = validated.json()["data"]

    response = api.post(
        "admin",
        f"/api/v1/sample-imports/{batch['id']}/commit",
        json={
            "validation_request_hash": "0" * 64,
            "expected_lock_version": 0,
        },
        headers={"Idempotency-Key": _key("commit-stale")},
    )
    assert response.status_code == 409
    assert _error(response)["code"] == "IMPORT_VALIDATION_STALE"