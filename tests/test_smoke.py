"""环境冒烟测试：验证隔离夹具、账号、模型发布与一次真实识别。"""
from __future__ import annotations

from conftest import upload_task


def test_model_is_published(published_model):
    assert published_model["model_id"]
    assert published_model["version"] == "syn-pytest-1"
    assert len(published_model["labels"]) == 8


def test_accounts_are_isolated(accounts):
    roles = {role: data["username"] for role, data in accounts.items()}
    assert roles["admin"] == "root"
    assert roles["manager"] == "manager1"
    assert roles["reviewer"] == "check1"
    assert roles["user"] == "user1"


def test_login_returns_role_and_session_cookie(api, accounts):
    expected_roles = {"admin": "admin", "manager": "admin", "reviewer": "reviewer", "user": "user"}
    for role, account in accounts.items():
        response = api.post(
            None,
            "/api/v1/auth/login",
            json={"username": account["username"], "password": account["password"]},
        )
        assert response.status_code == 200
        body = response.json()["data"]
        assert body["username"] == account["username"]
        assert body["role"] == expected_roles[role]
        assert api.cookie_name in response.cookies


def test_upload_normal_tile_reaches_review_queue(api, image_factory, published_model):
    label = published_model["labels"][0]
    content = image_factory(label, "normal")
    response = upload_task(api, "user", content)
    assert response.status_code == 201, response.text
    data = response.json()["data"]
    assert data["status"] == "REVIEW_QUEUED"
    assert data["candidates"], "合成模型应对同类测试图片给出候选"
    top = data["candidates"][0]
    assert top["rank"] == 1
    assert top["pattern_name"]
    assert top["distance"] > 0