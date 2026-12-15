"""异常输入、幂等、锁冲突与角色隔离测试。"""
from __future__ import annotations

import io
import uuid

from PIL import Image

from conftest import unique_image, upload_task


def _unique(content: bytes) -> bytes:
    """同一测试账号会按内容去重；需要“新建任务”时先扰动内容哈希。"""
    return unique_image(content, seed=uuid.uuid4().hex)


def _key(prefix: str = "k") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, response.text
    return body["error"]


def _png(color=(120, 30, 40), size=(96, 96)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


# ------------------------------------------------------------------ 异常输入


def test_non_image_file_is_rejected(api):
    response = upload_task(api, "user", b"this is not an image", filename="fake.png")
    assert response.status_code == 400
    error = _error(response)
    assert error["code"] == "IMAGE_DECODE_FAILED"


def test_empty_upload_is_rejected(api):
    response = upload_task(api, "user", b"", filename="empty.png")
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


def test_byte_limit_is_enforced(api):
    oversized = b"\0" * (10 * 1024 * 1024 + 1)
    response = upload_task(api, "user", oversized, filename="huge.png")
    assert response.status_code == 413
    assert _error(response)["code"] == "IMAGE_TOO_LARGE"


def test_pixel_limit_is_enforced(api):
    content = _png(size=(4500, 4500))
    response = upload_task(api, "user", content, filename="megapixels.png")
    assert response.status_code == 413
    assert _error(response)["code"] == "IMAGE_PIXEL_LIMIT_EXCEEDED"


def test_unsupported_format_is_rejected(api):
    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), (0, 0, 0)).save(buffer, format="GIF")
    response = upload_task(api, "user", buffer.getvalue(), filename="anim.gif")
    assert response.status_code == 400
    assert _error(response)["code"] == "IMAGE_UNSUPPORTED"


def test_invalid_client_metadata_is_rejected(api, image_factory, published_model):
    label = published_model["labels"][2]
    response = upload_task(
        api, "user", _unique(image_factory(label, "normal")), metadata="{not-json"
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


# --------------------------------------------------------------------- 幂等


def test_same_key_same_payload_replays_without_new_task(api, image_factory, published_model):
    content = _unique(image_factory(published_model["labels"][3], "normal"))
    key = _key("replay")
    first = upload_task(api, "user", content, key=key)
    assert first.status_code == 201
    task_id = first.json()["data"]["task_id"]

    second = upload_task(api, "user", content, key=key)
    assert second.status_code == 200
    assert second.headers.get("Idempotent-Replay") == "true"
    assert second.json()["data"]["task_id"] == task_id


def test_same_key_different_payload_is_conflict(api, image_factory, published_model):
    key = _key("conflict")
    first = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][3], "normal")), key=key
    )
    assert first.status_code == 201

    conflict = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][4], "normal")), key=key
    )
    assert conflict.status_code == 409
    assert _error(conflict)["code"] == "IDEMPOTENCY_PAYLOAD_CONFLICT"


def test_same_content_different_key_is_deduplicated(api, image_factory, published_model):
    content = _unique(image_factory(published_model["labels"][5], "normal"))
    first = upload_task(api, "user", content, key=_key("dedup-a"))
    second = upload_task(api, "user", content, key=_key("dedup-b"))
    assert first.status_code == 201
    assert second.status_code == 200
    data = second.json()["data"]
    assert data["deduplicated"] is True
    assert data["duplicate_of_task_id"] == first.json()["data"]["task_id"]


def test_missing_idempotency_key_is_validation_error(api):
    response = api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", _png(), "image/png")},
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


# ------------------------------------------------------------- 状态与锁冲突


def _assigned_task(api, image_factory, published_model, accounts) -> dict:
    created = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][6], "normal"))
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["data"]["task_id"]
    detail = api.get("manager", f"/api/v1/tasks/{task_id}").json()["data"]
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
    return api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]


def test_stale_lock_version_is_rejected(api, accounts, image_factory, published_model):
    created = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][6], "normal"))
    )
    task_id = created.json()["data"]["task_id"]
    detail = api.get("manager", f"/api/v1/tasks/{task_id}").json()["data"]

    stale = api.post(
        "manager",
        f"/api/v1/tasks/{task_id}/assign",
        json={
            "reviewer_id": accounts["reviewer"]["id"],
            "expected_lock_version": detail["lock_version"] + 99,
        },
        headers={"Idempotency-Key": _key("stale")},
    )
    assert stale.status_code == 409
    error = _error(stale)
    assert error["code"] == "LOCK_VERSION_CONFLICT"
    assert error["details"]["current_lock_version"] == detail["lock_version"]


def test_assign_rejects_non_reviewer(api, accounts, image_factory, published_model):
    created = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][6], "normal"))
    )
    task_id = created.json()["data"]["task_id"]
    detail = api.get("manager", f"/api/v1/tasks/{task_id}").json()["data"]
    response = api.post(
        "manager",
        f"/api/v1/tasks/{task_id}/assign",
        json={
            "reviewer_id": accounts["user"]["id"],
            "expected_lock_version": detail["lock_version"],
        },
        headers={"Idempotency-Key": _key("assign-user")},
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


def test_start_requires_review_queued_state(api, accounts, image_factory, published_model):
    task = _assigned_task(api, image_factory, published_model, accounts)
    task_id = task["task_id"]
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": task["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    )
    assert started.status_code == 200, started.text
    lock = started.json()["data"]["lock_version"]

    repeated = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": lock},
        headers={"Idempotency-Key": _key("start-again")},
    )
    assert repeated.status_code == 409
    assert _error(repeated)["code"] == "TASK_STATE_CONFLICT"


def test_reidentify_with_stale_lock_is_rejected(api, accounts, image_factory, published_model):
    task = _assigned_task(api, image_factory, published_model, accounts)
    task_id = task["task_id"]
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": task["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    ).json()["data"]
    detail = api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]
    response = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/reidentify",
        json={
            "asset_version_id": started["current_asset_version_id"],
            "parent_attempt_id": detail["current_attempt_id"],
            "expected_lock_version": detail["lock_version"] + 1,
        },
        headers={"Idempotency-Key": _key("reidentify-stale")},
    )
    assert response.status_code == 409
    assert _error(response)["code"] == "LOCK_VERSION_CONFLICT"


def test_confirm_validates_outcome_payload(api, accounts, image_factory, published_model):
    task = _assigned_task(api, image_factory, published_model, accounts)
    task_id = task["task_id"]
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": task["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    ).json()["data"]
    detail = api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]

    missing_reason = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/confirm",
        json={
            "outcome": "unable_to_determine",
            "expected_lock_version": detail["lock_version"],
            "asset_version_id": started["current_asset_version_id"],
            "parent_attempt_id": detail["current_attempt_id"],
            "add_to_sample": False,
        },
        headers={"Idempotency-Key": _key("confirm-no-reason")},
    )
    assert missing_reason.status_code == 400
    assert _error(missing_reason)["code"] == "VALIDATION_ERROR"

    unknown_pattern = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/confirm",
        json={
            "outcome": "confirmed",
            "pattern_id": str(uuid.uuid4()),
            "expected_lock_version": detail["lock_version"],
            "asset_version_id": started["current_asset_version_id"],
            "parent_attempt_id": detail["current_attempt_id"],
            "add_to_sample": False,
        },
        headers={"Idempotency-Key": _key("confirm-bad-pattern")},
    )
    assert unknown_pattern.status_code == 400
    assert _error(unknown_pattern)["code"] == "VALIDATION_ERROR"


def test_unable_to_determine_completes_task_without_pattern(
    api, accounts, image_factory, published_model
):
    task = _assigned_task(api, image_factory, published_model, accounts)
    task_id = task["task_id"]
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": task["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    ).json()["data"]
    detail = api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]
    confirmed = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/confirm",
        json={
            "outcome": "unable_to_determine",
            "reason": "图像不完整，无法判定图案",
            "expected_lock_version": detail["lock_version"],
            "asset_version_id": started["current_asset_version_id"],
            "parent_attempt_id": detail["current_attempt_id"],
            "add_to_sample": False,
        },
        headers={"Idempotency-Key": _key("confirm-unable")},
    )
    assert confirmed.status_code == 200, confirmed.text
    data = confirmed.json()["data"]
    assert data["status"] == "COMPLETED"
    assert data["final_outcome"] == "unable_to_determine"
    assert data["final_pattern_id"] is None
    assert data["ineligible_reason"] == "OUTCOME_UNABLE_TO_DETERMINE"


def test_unknown_task_is_not_found(api):
    response = api.get("admin", f"/api/v1/tasks/{uuid.uuid4()}")
    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"


# --------------------------------------------------------------- 角色隔离


def test_unauthenticated_request_is_rejected(api):
    api.http.cookies.clear()
    response = api.get(None, "/api/v1/tasks")
    assert response.status_code == 401


def test_reviewer_cannot_create_task(api, image_factory, published_model):
    response = upload_task(
        api, "reviewer", _unique(image_factory(published_model["labels"][0], "normal"))
    )
    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"


def test_user_cannot_read_review_queue(api):
    response = api.get("user", "/api/v1/review-queue")
    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"


def test_user_cannot_read_other_users_task(api, image_factory, published_model):
    created = upload_task(
        api, "manager", _unique(image_factory(published_model["labels"][7], "normal"))
    )
    assert created.status_code == 201
    task_id = created.json()["data"]["task_id"]
    response = api.get("user", f"/api/v1/tasks/{task_id}")
    assert response.status_code == 404


def test_reviewer_cannot_read_unassigned_task(api, image_factory, published_model):
    created = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][7], "normal"))
    )
    task_id = created.json()["data"]["task_id"]
    response = api.get("reviewer", f"/api/v1/tasks/{task_id}")
    assert response.status_code == 404


def test_task_list_is_scoped_by_role(api, image_factory, published_model, accounts):
    created = upload_task(
        api, "user", _unique(image_factory(published_model["labels"][0], "rotated"))
    )
    task_id = created.json()["data"]["task_id"]

    user_items = api.get("user", "/api/v1/tasks").json()["data"]["items"]
    assert any(item["task_id"] == task_id for item in user_items)
    assert all(item["owner_user_id"] == accounts["user"]["id"] for item in user_items)

    admin_items = api.get("admin", "/api/v1/tasks").json()["data"]["items"]
    assert any(item["task_id"] == task_id for item in admin_items)