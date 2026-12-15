from __future__ import annotations


def test_user_and_admin_web_are_served(client):
    # 旧 /app 入口已下线：统一跳转到新入口端
    legacy = client.get("/app", follow_redirects=False)
    assert legacy.status_code == 307 and legacy.headers["location"] == "/"
    assert client.get("/app/pc", follow_redirects=False).status_code == 307
    assert client.get("/app/mobile", follow_redirects=False).status_code == 307

    # 新版入口端 /，登录后分流到 /user 与 /admin 两套前端（portal/）
    entry = client.get("/")
    assert entry.status_code == 200
    assert "/portal/static/entry.js" in entry.text
    assert "花砖识闽南" in entry.text

    admin = client.get("/admin")
    assert admin.status_code == 200
    assert "管理后台" in admin.text
    assert "/portal/static/admin/app.js" in admin.text

    admin_script = client.get("/portal/static/admin/app.js")
    assert admin_script.status_code == 200
    assert "花砖库" in admin_script.text and "复核台" in admin_script.text

    user_page = client.get("/user")
    assert user_page.status_code == 200
    assert "/portal/static/user/app.js" in user_page.text

    # 静态资源路径穿越必须被拒绝（URL 编码形式才能真正到达静态路由）
    assert client.get("/portal/static/..%2f..%2fbackend/app/main.py").status_code == 404
    assert client.get("/portal/static/%2e%2e/%2e%2e/backend/app/main.py").status_code == 404
    # 未匹配路径不再兜底到旧前端
    assert client.get("/some/unknown/path").status_code == 404
    assert client.get("/backend/app/main.py").status_code == 404


def test_legacy_layout_entries_redirect_to_portal(client):
    for path in ("/app/pc", "/app/mobile", "/app/some/deep/link"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 307 and response.headers["location"] == "/"
