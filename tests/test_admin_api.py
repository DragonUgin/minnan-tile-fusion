"""管理面 API 测试：图案档案、用户、配置/模型、监控与导出。"""
from __future__ import annotations

import uuid

from conftest import unique_image, upload_task


def _key(prefix: str = "k") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _unique(content: bytes) -> bytes:
    return unique_image(content, seed=uuid.uuid4().hex)


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, response.text
    return body["error"]


def _create_task(api, image_factory, published_model, role: str = "user") -> str:
    created = upload_task(
        api, role, _unique(image_factory(published_model["labels"][2], "normal"))
    )
    assert created.status_code == 201, created.text
    return created.json()["data"]["task_id"]


# ------------------------------------------------------------------- patterns


def test_pattern_crud_and_alias_lifecycle(api):
    code = f"api-{uuid.uuid4().hex[:10]}"
    created = api.post(
        "admin",
        "/api/v1/patterns",
        json={"code": code, "name": "测试图案", "description": "管理面测试"},
    )
    assert created.status_code == 201, created.text
    pattern = created.json()["data"]
    pattern_id = pattern["id"]
    assert pattern["code"].casefold() == code.casefold()
    assert pattern["status"] == "active"

    listing = api.get("reviewer", "/api/v1/patterns", params={"query": code})
    assert listing.status_code == 200
    assert any(item["id"] == pattern_id for item in listing.json()["data"]["items"])

    detail = api.get("reviewer", f"/api/v1/patterns/{pattern_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["code"].casefold() == code.casefold()

    patched = api.request(
        "admin",
        "PATCH",
        f"/api/v1/patterns/{pattern_id}",
        json={"name": "测试图案（改名）", "status": "inactive"},
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["name"] == "测试图案（改名）"
    assert patched.json()["data"]["status"] == "inactive"

    alias = api.post(
        "admin",
        f"/api/v1/patterns/{pattern_id}/aliases",
        json={"alias": "别名甲", "source": "manual"},
    )
    assert alias.status_code == 201, alias.text
    alias_id = alias.json()["data"]["id"]

    aliases = api.get("reviewer", f"/api/v1/patterns/{pattern_id}/aliases")
    assert aliases.status_code == 200
    assert any(item["id"] == alias_id for item in aliases.json()["data"]["items"])

    deleted_alias = api.request("admin", "DELETE", f"/api/v1/pattern-aliases/{alias_id}")
    assert deleted_alias.status_code == 200
    assert deleted_alias.json()["data"]["deleted"] is True

    deleted = api.request("admin", "DELETE", f"/api/v1/patterns/{pattern_id}")
    assert deleted.status_code == 200
    assert api.get("admin", f"/api/v1/patterns/{pattern_id}").status_code == 404


def test_pattern_requires_admin_for_writes(api):
    code = f"guard-{uuid.uuid4().hex[:10]}"
    response = api.post("reviewer", "/api/v1/patterns", json={"code": code, "name": "x"})
    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"


def test_pattern_rejects_invalid_code(api):
    response = api.post("admin", "/api/v1/patterns", json={"code": "!", "name": "x"})
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------------- users


def test_user_management_lifecycle(api):
    username = f"temp_{uuid.uuid4().hex[:8]}"
    password = "Temp-Pass-2024"

    created = api.post(
        "admin",
        "/api/v1/users",
        json={
            "username": username,
            "display_name": "临时复核员",
            "password": password,
            "role": "reviewer",
            "must_change_password": False,
        },
    )
    assert created.status_code == 201, created.text
    user_id = created.json()["data"]["id"]
    assert created.json()["data"]["role"] == "reviewer"

    listing = api.get("admin", "/api/v1/users", params={"role": "reviewer"})
    assert listing.status_code == 200
    assert any(item["id"] == user_id for item in listing.json()["data"]["items"])

    detail = api.get("admin", f"/api/v1/users/{user_id}")
    assert detail.json()["data"]["username"] == username

    patched = api.request(
        "admin", "PATCH", f"/api/v1/users/{user_id}", json={"display_name": "改名复核员"}
    )
    assert patched.status_code == 200
    assert patched.json()["data"]["display_name"] == "改名复核员"

    reset = api.post(
        "admin",
        f"/api/v1/users/{user_id}/password-reset",
        json={"temporary_password": "Reset-Pass-2024"},
    )
    assert reset.status_code == 200
    assert reset.json()["data"]["reset"] is True

    relogin = api.post(
        None, "/api/v1/auth/login", json={"username": username, "password": "Reset-Pass-2024"}
    )
    assert relogin.status_code == 200

    revoked = api.post("admin", f"/api/v1/users/{user_id}/sessions/revoke")
    assert revoked.status_code == 200
    assert revoked.json()["data"]["revoked"] is True

    disabled = api.request("admin", "PATCH", f"/api/v1/users/{user_id}", json={"status": "disabled"})
    assert disabled.status_code == 200
    denied = api.post(
        None, "/api/v1/auth/login", json={"username": username, "password": "Reset-Pass-2024"}
    )
    assert denied.status_code == 401


def test_user_cannot_manage_other_users(api, accounts):
    response = api.get("user", "/api/v1/users")
    assert response.status_code == 403

    other = api.post(
        "user",
        f"/api/v1/users/{accounts['reviewer']['id']}/sessions/revoke",
    )
    assert other.status_code == 403


def test_user_patch_requires_explicit_change(api, accounts):
    response = api.request(
        "admin", "PATCH", f"/api/v1/users/{accounts['reviewer']['id']}", json={}
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


# ---------------------------------------------------------------- configs/models


def test_config_and_model_read_endpoints(api, published_model):
    configs = api.get("admin", "/api/v1/configs")
    assert configs.status_code == 200
    items = configs.json()["data"]["items"]
    assert items
    config_id = items[0]["id"]

    detail = api.get("admin", f"/api/v1/configs/{config_id}")
    assert detail.status_code == 200
    assert detail.json()["data"]["status"] in {"published", "validated", "draft", "retired"}

    models = api.get("admin", "/api/v1/models", params={"status": "published"})
    assert models.status_code == 200
    assert models.json()["data"]["items"]

    current = api.get("admin", "/api/v1/models/current")
    assert current.status_code == 200
    assert current.json()["data"]["is_synthetic"] is True

    missing = api.get("admin", f"/api/v1/models/{uuid.uuid4()}")
    assert missing.status_code == 404


def test_models_require_admin(api):
    assert api.get("reviewer", "/api/v1/models").status_code == 403
    assert api.get("reviewer", "/api/v1/configs").status_code == 403


# ------------------------------------------------------------------ monitoring


def test_monitoring_and_audit_logs(api, published_model):
    overview = api.get("admin", "/api/v1/monitoring/overview")
    assert overview.status_code == 200
    assert isinstance(overview.json()["data"], dict)
    assert overview.json()["data"]

    metrics = api.get("admin", "/api/v1/monitoring/metrics")
    assert metrics.status_code == 200
    assert "recognition_duration" in metrics.json()["data"]

    logs = api.get("admin", "/api/v1/audit-logs", params={"page_size": 5})
    assert logs.status_code == 200
    assert logs.json()["data"]["items"]

    denied = api.get("admin", "/api/v1/audit-logs", params={"result": "denied"})
    assert denied.status_code == 200

    assert api.get("reviewer", "/api/v1/monitoring/overview").status_code == 403


def test_monitoring_live_rejects_non_loopback_client(api):
    # TestClient 的 client host 为 "testclient"，不能按回环地址放行
    response = api.get(None, "/api/v1/monitoring/live")
    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"


# ---------------------------------------------------------------------- exports


def _create_export(api, role: str, task_id: str, fmt: str, **include):
    return api.post(
        role,
        "/api/v1/exports",
        json={"format": fmt, "scope": {"task_ids": [task_id]}, "include": include},
        headers={"Idempotency-Key": _key(f"export-{fmt}")},
    )


def test_export_json_csv_zip_and_download(api, image_factory, published_model):
    task_id = _create_task(api, image_factory, published_model, role="user")

    for fmt in ("json", "csv", "zip"):
        response = _create_export(
            api, "user", task_id, fmt, original_assets=True, attempts=True, review_actions=True
        )
        assert response.status_code in (200, 201), response.text
        data = response.json()["data"]
        export_id = data.get("export_id") or data.get("id")
        assert export_id, data

        content = api.get("user", f"/api/v1/exports/{export_id}/content")
        assert content.status_code == 200, content.text
        assert len(content.content) > 0
        assert content.headers["x-content-sha256"]

        detail = api.get("user", f"/api/v1/exports/{export_id}")
        assert detail.status_code == 200

        deleted = api.request("user", "DELETE", f"/api/v1/exports/{export_id}")
        assert deleted.status_code == 200
        after_delete = api.get("user", f"/api/v1/exports/{export_id}/content")
        assert after_delete.status_code == 410
        assert _error(after_delete)["code"] == "EXPORT_EXPIRED"


def test_export_scoped_to_visible_tasks(api, image_factory, published_model, accounts):
    manager_task = _create_task(api, image_factory, published_model, role="manager")
    forbidden = _create_export(api, "user", manager_task, "json")
    assert forbidden.status_code in (403, 404)

    assert api.get("user", f"/api/v1/exports/{uuid.uuid4()}").status_code == 404


def test_export_unknown_id_is_not_found(api):
    response = api.get("user", f"/api/v1/exports/{uuid.uuid4()}")
    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"