"""识别任务最小闭环集成测试。

路径：上传 -> 自动识别候选 -> 管理员分派 -> 复核员开始复核 -> 裁剪派生版本
-> 显式重识别新 attempt -> 人工确认完成。
"""
from __future__ import annotations

import uuid

from conftest import unique_image, upload_task


def _unique(content: bytes) -> bytes:
    """同一测试账号会按内容去重；需要“新建任务”时先扰动内容哈希。"""
    return unique_image(content, seed=uuid.uuid4().hex)


def _key(prefix: str = "k") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _detail(api, role: str, task_id: str) -> dict:
    response = api.get(role, f"/api/v1/tasks/{task_id}")
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_full_review_cycle_from_upload_to_confirmation(
    api, image_factory, published_model, accounts
):
    label = published_model["labels"][0]
    created = upload_task(api, "user", _unique(image_factory(label, "normal")))
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    task_id = data["task_id"]
    assert data["status"] == "REVIEW_QUEUED"
    assert data["candidates"]

    detail = _detail(api, "user", task_id)
    assert detail["owner_user_id"] == accounts["user"]["id"]
    assert detail["current_attempt"]["sequence_no"] == 1
    assert detail["current_attempt"]["status"] == "succeeded"
    assert detail["candidates"][0]["gate_passed"] in (True, False)
    assert detail["model"]["is_synthetic"] is True

    # 未分派时复核员队列不含该任务
    queue = api.get("reviewer", "/api/v1/review-queue")
    assert queue.status_code == 200
    assert all(item["task_id"] != task_id for item in queue.json()["data"]["items"])

    assigned = api.post(
        "manager",
        f"/api/v1/tasks/{task_id}/assign",
        json={
            "reviewer_id": accounts["reviewer"]["id"],
            "expected_lock_version": detail["lock_version"],
        },
        headers={"Idempotency-Key": _key("assign")},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["data"]["assignee_user_id"] == accounts["reviewer"]["id"]

    queue = api.get("reviewer", "/api/v1/review-queue")
    assert any(item["task_id"] == task_id for item in queue.json()["data"]["items"])

    detail = _detail(api, "reviewer", task_id)
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": detail["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    )
    assert started.status_code == 200, started.text
    assert started.json()["data"]["status"] == "REVIEWING"

    package = api.get("reviewer", f"/api/v1/tasks/{task_id}/work-package")
    assert package.status_code == 200
    body = package.json()["data"]
    assert body["task_id"] == task_id
    assert body["candidates"]
    assert len(body["versions"]) == 1

    detail = _detail(api, "reviewer", task_id)
    base_version_id = detail["current_asset_version_id"]
    version = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/versions",
        json={
            "base_version_id": base_version_id,
            "operations": [
                {
                    "type": "crop_rect",
                    "rect": {"x": 0.1, "y": 0.1, "width": 0.8, "height": 0.8},
                }
            ],
            "expected_lock_version": detail["lock_version"],
        },
        headers={"Idempotency-Key": _key("version")},
    )
    assert version.status_code == 201, version.text
    version_data = version.json()["data"]
    new_version_id = version_data["version"]["version_id"]
    assert version_data["version"]["version_no"] == 2
    assert version_data["version"]["creation_reason"] == "edit"
    assert version_data["current_asset_version_id"] == new_version_id

    detail = _detail(api, "reviewer", task_id)
    parent_attempt_id = detail["current_attempt_id"]
    reidentified = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/reidentify",
        json={
            "asset_version_id": new_version_id,
            "parent_attempt_id": parent_attempt_id,
            "expected_lock_version": detail["lock_version"],
        },
        headers={"Idempotency-Key": _key("reidentify")},
    )
    assert reidentified.status_code == 202, reidentified.text
    assert reidentified.json()["data"]["attempt"]["parent_attempt_id"] == parent_attempt_id

    detail = _detail(api, "reviewer", task_id)
    assert detail["status"] == "REVIEWING"
    assert detail["current_attempt"]["sequence_no"] == 2
    assert detail["current_attempt"]["trigger_type"] == "explicit_reidentify"
    assert detail["current_attempt"]["input_asset_version_id"] == new_version_id
    assert detail["current_attempt"]["status"] == "succeeded"
    assert detail["candidates"]

    chosen_pattern = detail["candidates"][0]["pattern_id"]
    confirmed = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/confirm",
        json={
            "outcome": "confirmed",
            "pattern_id": chosen_pattern,
            "reason": "端到端集成测试确认",
            "expected_lock_version": detail["lock_version"],
            "asset_version_id": new_version_id,
            "parent_attempt_id": detail["current_attempt_id"],
            "add_to_sample": True,
        },
        headers={"Idempotency-Key": _key("confirm")},
    )
    assert confirmed.status_code == 200, confirmed.text
    confirmed_data = confirmed.json()["data"]
    assert confirmed_data["status"] == "COMPLETED"
    assert confirmed_data["final_pattern_id"] == chosen_pattern
    assert confirmed_data["final_outcome"] == "confirmed"

    final = _detail(api, "user", task_id)
    assert final["status"] == "COMPLETED"
    assert final["confirmed_by"] == accounts["reviewer"]["id"]
    assert final["current_attempt"]["sequence_no"] == 2

    attempts = api.get("user", f"/api/v1/tasks/{task_id}/attempts")
    assert attempts.status_code == 200
    assert [item["sequence_no"] for item in attempts.json()["data"]["items"]] == [2, 1]

    versions = api.get("user", f"/api/v1/tasks/{task_id}/versions")
    assert [item["version_no"] for item in versions.json()["data"]["items"]] == [1, 2]

    actions = api.get("reviewer", f"/api/v1/tasks/{task_id}/work-package").json()["data"][
        "review_actions"
    ]
    action_types = [action["action_type"] for action in actions]
    assert "edit" in action_types
    assert "confirm" in action_types


def test_unknown_pattern_stays_for_manual_review(api, image_factory, published_model):
    # unknown 类不进训练标签，但测试图片仍由同一生成器产出，用于验证拒识。
    unknown_files = sorted(
        path
        for path in published_model["images_dir"].iterdir()
        if path.name.startswith("syn-unknown") and "__normal" in path.name
    )
    assert unknown_files, "应存在 unknown 类合成测试图片"
    created = upload_task(api, "user", _unique(unknown_files[0].read_bytes()), filename="unknown.png")
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["status"] == "REVIEW_QUEUED"
    assert data["candidates"]
    top1 = data["candidates"][0]
    assert top1["pattern_code"] in published_model["labels"]
    assert top1["gate_passed"] is False


def test_low_texture_image_is_flagged_and_routed_to_review(api, image_factory, published_model):
    label = published_model["labels"][0]
    created = upload_task(api, "user", _unique(image_factory(label, "low_texture")))
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["status"] == "REVIEW_QUEUED"
    codes = {warning["code"] for warning in data["warnings"]}
    assert "QUALITY_BLUR_SUSPECTED" in codes


def test_flat_image_without_descriptors_returns_empty_candidates(api):
    from PIL import Image
    import io

    buffer = io.BytesIO()
    Image.new("RGB", (160, 160), (127, 127, 127)).save(buffer, format="PNG")
    created = upload_task(api, "user", buffer.getvalue(), filename="flat.png")
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    assert data["status"] == "REVIEW_QUEUED"
    assert data["candidates"] == []
    codes = {warning["code"] for warning in data["warnings"]}
    assert "NO_VALID_DESCRIPTORS" in codes


def test_reviewer_work_package_exposes_versions_and_actions(
    api, image_factory, published_model, accounts
):
    label = published_model["labels"][1]
    created = upload_task(api, "user", _unique(image_factory(label, "normal")))
    task_id = created.json()["data"]["task_id"]
    detail = _detail(api, "manager", task_id)
    api.post(
        "manager",
        f"/api/v1/tasks/{task_id}/assign",
        json={
            "reviewer_id": accounts["reviewer"]["id"],
            "expected_lock_version": detail["lock_version"],
        },
        headers={"Idempotency-Key": _key("assign")},
    )
    detail = _detail(api, "reviewer", task_id)
    api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": detail["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    )
    package = api.get("reviewer", f"/api/v1/tasks/{task_id}/work-package").json()["data"]
    assert package["status"] == "REVIEWING"
    assert package["original_asset"]["asset_id"]
    assert package["current_asset"]["asset_id"] == package["original_asset"]["asset_id"]
    assert [action["action_type"] for action in package["review_actions"]] == [
        "create",
        "assign",
        "start",
    ]