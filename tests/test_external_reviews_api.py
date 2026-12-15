"""外部复核 HTTP 入口（`api/external_reviews.py`）的路由挂载与契约测试。

覆盖：
- 会话鉴权、任务可见性与角色隔离（401/403/404）；
- 提交成功（本地适配器）、幂等重放、幂等键跨任务冲突、非法幂等键；
- job 查询的 admin/reviewer/user 视图差异；
- 取消的 admin 要求、锁版本冲突与本地同步终态语义；
- 回调鉴权的 503/401、回调 body 的 422、迟到事件、重复事件与未知 job；
- 非复核态任务（COMPLETED）提交的 409 `TASK_STATE_CONFLICT`；
- OpenAPI 已挂载 4 条外部复核路由。

说明：断言以 `services/external_reviews.py` 的实际实现为准；与需求描述冲突处已在
对应用例注释中说明原因，未为了让断言通过而放宽服务语义。
"""
from __future__ import annotations

import uuid

import pytest

from conftest import unique_image, upload_task

SUBMIT_PATH = "/api/v1/tasks/{task_id}/external-review-jobs"
JOB_PATH = "/api/v1/external-review-jobs/{job_id}"
CANCEL_PATH = "/api/v1/external-review-jobs/{job_id}/cancel"
CALLBACK_PATH = "/api/v1/integrations/review-jobs/{job_id}/callback"

# 本文件创建并分派给 reviewer 的任务；用例结束后统一释放，避免跨文件的
# `GET /review-queue` 第一页出现累积溢出（队列按 created_at 升序分页）。
_ASSIGNED_TASK_IDS: list[str] = []


@pytest.fixture(autouse=True)
def _release_assigned_tasks():
    _ASSIGNED_TASK_IDS.clear()
    yield
    if not _ASSIGNED_TASK_IDS:
        return
    from app.db.session import SessionLocal
    from app.models import RecognitionTask

    with SessionLocal() as session, session.begin():
        for task_id in _ASSIGNED_TASK_IDS:
            task = session.get(RecognitionTask, task_id)
            if task is not None and task.assignee_user_id is not None:
                task.assignee_user_id = None
                task.status = "REVIEW_QUEUED"


# --------------------------------------------------------------------- helpers


def _key(prefix: str = "ext") -> str:
    return f"{prefix}-{uuid.uuid4().hex}"


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, response.text
    return body["error"]


def _unique(content: bytes) -> bytes:
    """同一账号会按内容去重；新建任务前扰动内容哈希。"""
    return unique_image(content, seed=uuid.uuid4().hex)


def _create_task(api, image_factory, published_model, role: str, index: int) -> str:
    labels = published_model["labels"]
    content = _unique(image_factory(labels[index % len(labels)], "normal"))
    created = upload_task(api, role, content)
    assert created.status_code == 201, created.text
    return created.json()["data"]["task_id"]


def _assign(api, accounts, task_id: str) -> dict:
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
    _ASSIGNED_TASK_IDS.append(task_id)
    return api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]


def _assigned_task(
    api,
    accounts,
    image_factory,
    published_model,
    *,
    uploader: str = "user",
    index: int = 3,
) -> tuple[dict, str]:
    task_id = _create_task(api, image_factory, published_model, uploader, index)
    return _assign(api, accounts, task_id), task_id


def _submit(api, role: str, task_id: str, key: str | None = None):
    return api.post(
        role,
        SUBMIT_PATH.format(task_id=task_id),
        headers={"Idempotency-Key": key or _key("submit")},
    )


def _callback_event(job_data: dict, *, status: str = "succeeded") -> dict:
    from app.schemas.review_v1 import (
        REVIEW_SCHEMA_VERSION,
        ReviewCallback,
        review_callback_hash,
    )

    request = job_data["request"]
    event = {
        "schema_version": REVIEW_SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "occurred_at": "2026-11-22T00:00:00Z",
        "status": {
            "schema_version": REVIEW_SCHEMA_VERSION,
            "job_id": request["job"]["job_id"],
            "request_id": request["job"]["request_id"],
            "idempotency_key": request["job"]["idempotency_key"],
            "request_hash": request["job"]["request_hash"],
            "task_id": request["task"]["task_id"],
            "attempt_id": request["attempt"]["attempt_id"],
            "status": status,
            "updated_at": "2026-11-22T00:00:00Z",
        },
    }
    draft = ReviewCallback.model_validate({**event, "event_hash": "0" * 64})
    event["event_hash"] = review_callback_hash(draft)
    return event



def _set_job_status(job_id: str, status: str) -> None:
    """测试准备：把 job 状态置为可接收回调的非终态。"""
    from sqlalchemy.orm.attributes import flag_modified

    from app.db.session import SessionLocal
    from app.models import ExternalReviewJob

    with SessionLocal() as session, session.begin():
        job = session.get(ExternalReviewJob, job_id)
        assert job is not None, job_id
        job.status = status
        job.next_retry_at = None
        job.last_error_code = None
        job.response_json = dict(job.response_json or {})
        flag_modified(job, "response_json")


def _job_status(job_id: str) -> tuple[str, str | None]:
    import copy

    from app.db.session import SessionLocal
    from app.models import ExternalReviewJob

    with SessionLocal() as session:
        job = session.get(ExternalReviewJob, job_id)
        assert job is not None, job_id
        response = copy.deepcopy(job.response_json or {})
    return job.status, job.last_error_code


def _patch_callback_token(monkeypatch, token: str | None) -> None:
    """回调 token 由服务持有的 Settings 实例读取。

    `get_settings()` 每次返回新实例，而 `get_external_review_service()` 经
    lru_cache 持有首建实例，因此必须 patch 服务实际持有的 settings。
    """
    from app.api.external_reviews import get_external_review_service

    monkeypatch.setattr(
        get_external_review_service().settings,
        "external_review_callback_token",
        token,
    )


# ------------------------------------------------------------------ 认证与可见性


def test_submit_requires_login(api):
    api.http.cookies.clear()
    response = api.post(
        None,
        SUBMIT_PATH.format(task_id=uuid.uuid4()),
        headers={"Idempotency-Key": _key("anon")},
    )
    assert response.status_code == 401
    assert _error(response)["code"] == "AUTH_REQUIRED"


def test_owner_user_cannot_submit_own_task(api, image_factory, published_model):
    task_id = _create_task(api, image_factory, published_model, "user", 1)
    response = _submit(api, "user", task_id)
    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"


# ------------------------------------------------------------------ 提交与幂等


def test_reviewer_submit_requires_assignment_then_succeeds(
    api, accounts, image_factory, published_model
):
    task_id = _create_task(api, image_factory, published_model, "user", 2)

    denied = _submit(api, "reviewer", task_id)
    assert denied.status_code == 404
    assert _error(denied)["code"] == "RESOURCE_NOT_FOUND"

    _assign(api, accounts, task_id)
    accepted = _submit(api, "reviewer", task_id)
    assert accepted.status_code == 202, accepted.text
    data = accepted.json()["data"]
    assert data["adapter_type"] == "local"
    assert data["schema_version"] == "review.v1"
    assert isinstance(data["status"], str) and data["status"]
    # LocalReviewAdapter 同步执行，提交即 succeeded。
    assert data["status"] == "succeeded"
    # lock_version 仅 admin 视图返回，reviewer 视图不得泄露。
    assert "lock_version" not in data
    assert accepted.headers.get("Idempotent-Replay") is None


def test_submit_same_key_replays_identical_job(
    api, accounts, image_factory, published_model
):
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=4)
    key = _key("replay")

    first = _submit(api, "reviewer", task_id, key)
    second = _submit(api, "reviewer", task_id, key)
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    assert second.headers.get("Idempotent-Replay") == "true"
    assert second.json()["data"]["idempotent_replay"] is True
    assert first.json()["data"]["job_id"] == second.json()["data"]["job_id"]


def test_submit_same_key_on_other_task_conflicts(
    api, accounts, image_factory, published_model
):
    _task_a, task_a_id = _assigned_task(
        api, accounts, image_factory, published_model, index=5
    )
    _task_b, task_b_id = _assigned_task(
        api, accounts, image_factory, published_model, index=6
    )
    key = _key("cross-task")

    assert _submit(api, "reviewer", task_a_id, key).status_code == 202
    conflict = _submit(api, "reviewer", task_b_id, key)
    assert conflict.status_code == 409
    assert _error(conflict)["code"] == "IDEMPOTENCY_PAYLOAD_CONFLICT"


def test_submit_rejects_invalid_idempotency_key(
    api, accounts, image_factory, published_model
):
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=7)
    response = _submit(api, "reviewer", task_id, "bad key with spaces")
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


def test_submit_records_adapter_failure(
    api, accounts, image_factory, published_model, monkeypatch
):
    from app.api.external_reviews import get_external_review_service
    from app.core.errors import AppError
    from app.services.review_adapters import LocalReviewAdapter

    class _TimeoutAdapter(LocalReviewAdapter):
        async def submit(self, request, retry_guard=None):
            raise AppError(504, "EXTERNAL_REVIEW_TIMEOUT", "外部复核请求超时")

    monkeypatch.setattr(get_external_review_service(), "adapter", _TimeoutAdapter())
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=4)

    response = _submit(api, "reviewer", task_id)
    assert response.status_code == 504
    assert _error(response)["code"] == "EXTERNAL_REVIEW_TIMEOUT"

    from sqlalchemy import select

    from app.db.session import SessionLocal
    from app.models import ExternalReviewJob

    with SessionLocal() as session:
        job = session.scalar(
            select(ExternalReviewJob).where(ExternalReviewJob.task_id == task_id)
        )
        assert job is not None
        # 提交失败必须落库为 timed_out，并保留错误码供后续查询与重试判断。
        assert job.status == "timed_out"
        assert job.last_error_code == "EXTERNAL_REVIEW_TIMEOUT"


def test_submit_http_adapter_type_builds_callback_context(
    api, accounts, image_factory, published_model, monkeypatch
):
    from app.api.external_reviews import get_external_review_service
    from app.services.review_adapters import LocalReviewAdapter

    service = get_external_review_service()
    # 仅切换 adapter_type 与请求构造分支，实际提交仍交给本地适配器，避免真实网络。
    monkeypatch.setattr(service.settings, "http_review_enabled", True)
    monkeypatch.setattr(service, "adapter", LocalReviewAdapter())
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=3)

    response = _submit(api, "reviewer", task_id)
    assert response.status_code == 202, response.text
    data = response.json()["data"]
    assert data["adapter_type"] == "http"
    assert [item["code"] for item in data["unresolved"]] == [
        "ASSET_DOWNLOAD_AUTHORIZATION_PENDING",
        "ASSET_DOWNLOAD_AUTHORIZATION_PENDING",
    ]

    job_id = data["job_id"]
    admin = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"]
    callback = admin["request"]["callback"]
    assert callback["callback_url"].endswith(
        f"/api/v1/integrations/review-jobs/{job_id}/callback"
    )
    assert callback["signature_versions"] == ["bearer-sha256"]
    for asset in admin["request"]["assets"]:
        assert f"external_review_job_id={job_id}" in asset["download_url"]


# ------------------------------------------------------------------ job 查询


def test_admin_job_view_exposes_lock_version(
    api, accounts, image_factory, published_model
):
    task, task_id = _assigned_task(
        api, accounts, image_factory, published_model, uploader="manager", index=0
    )
    accepted = _submit(api, "reviewer", task_id)
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["data"]["job_id"]

    response = api.get("admin", JOB_PATH.format(job_id=job_id))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["job_id"] == job_id
    assert data["task_id"] == task_id
    assert data["lock_version"] == task["lock_version"]
    assert data["idempotency_key"]
    assert data["request"]["schema_version"] == "review.v1"


def test_assigned_reviewer_can_read_job(api, accounts, image_factory, published_model):
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=2)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]

    response = api.get("reviewer", JOB_PATH.format(job_id=job_id))
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["job_id"] == job_id
    assert data["adapter_type"] == "local"
    # reviewer 视图同样不返回 lock_version。
    assert "lock_version" not in data


def test_unrelated_user_cannot_read_job(api, accounts, image_factory, published_model):
    # 任务由 manager（admin 角色）上传，owner 不是 user1；分派给 reviewer 后由 reviewer 提交。
    _task, task_id = _assigned_task(
        api, accounts, image_factory, published_model, uploader="manager", index=1
    )
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]

    response = api.get("user", JOB_PATH.format(job_id=job_id))
    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"


# ------------------------------------------------------------------ 取消


def test_cancel_requires_admin(api, accounts, image_factory, published_model):
    task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=3)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]

    response = api.post(
        "reviewer",
        CANCEL_PATH.format(job_id=job_id),
        json={"expected_lock_version": task["lock_version"]},
    )
    assert response.status_code == 403
    assert _error(response)["code"] == "FORBIDDEN"


def test_cancel_rejects_stale_lock_version(api, accounts, image_factory, published_model):
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=4)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    lock_version = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"][
        "lock_version"
    ]

    response = api.post(
        "admin",
        CANCEL_PATH.format(job_id=job_id),
        json={"expected_lock_version": lock_version + 1},
    )
    assert response.status_code == 409
    error = _error(response)
    # 服务层对过期锁统一使用 LOCK_VERSION_CONFLICT（与任务态冲突区分）。
    assert error["code"] == "LOCK_VERSION_CONFLICT"
    assert error["details"]["current_lock_version"] == lock_version


def test_cancel_with_current_lock_returns_local_terminal_status(
    api, accounts, image_factory, published_model
):
    """正确锁版本取消走通正路径：200，本地同步终态保持 succeeded。

    `LocalReviewAdapter.submit` 同步返回 succeeded，`_finish_cancel` 明确
    “本地同步完成的 job 取消仍返回 succeeded，不能倒写成 cancelled”。
    请求快照 round-trip 由 `ReviewCandidate.margin`/`similarity_score` 的
    None 默认值保证，无需在测试内补数据。
    """
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=5)
    accepted = _submit(api, "reviewer", task_id)
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["data"]["job_id"]
    lock_version = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"][
        "lock_version"
    ]

    response = api.post(
        "admin",
        CANCEL_PATH.format(job_id=job_id),
        json={"expected_lock_version": lock_version},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["job_id"] == job_id
    assert data["lock_version"] == lock_version
    assert data["status"] == "succeeded"
    assert data["last_error_code"] is None


def test_cancel_persists_terminal_status_without_snapshot_error(
    api, accounts, image_factory, published_model
):
    """取消成功后持久化状态为 succeeded，且不再因快照无效写入 TASK_STATE_CONFLICT。"""
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=1)
    accepted = _submit(api, "reviewer", task_id)
    assert accepted.status_code == 202, accepted.text
    job_id = accepted.json()["data"]["job_id"]
    lock_version = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"][
        "lock_version"
    ]

    response = api.post(
        "admin",
        CANCEL_PATH.format(job_id=job_id),
        json={"expected_lock_version": lock_version},
    )
    assert response.status_code == 200, response.text
    status, error_code = _job_status(job_id)
    assert (status, error_code) == ("succeeded", None)
    assert error_code != "TASK_STATE_CONFLICT"


def test_cancel_records_adapter_failure(
    api, accounts, image_factory, published_model, monkeypatch
):
    from app.api.external_reviews import get_external_review_service
    from app.core.errors import AppError
    from app.services.review_adapters import LocalReviewAdapter

    class _FailingCancelAdapter(LocalReviewAdapter):
        async def cancel(self, request, expected_lock_version):
            raise AppError(409, "TASK_STATE_CONFLICT", "任务状态已变化，取消被拒绝")

    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=2)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    lock_version = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"][
        "lock_version"
    ]

    monkeypatch.setattr(get_external_review_service(), "adapter", _FailingCancelAdapter())

    response = api.post(
        "admin",
        CANCEL_PATH.format(job_id=job_id),
        json={"expected_lock_version": lock_version},
    )
    assert response.status_code == 409
    assert _error(response)["code"] == "TASK_STATE_CONFLICT"
    status, error_code = _job_status(job_id)
    assert status == "succeeded"  # 取消失败不回写 job 主状态
    assert error_code == "TASK_STATE_CONFLICT"


# ------------------------------------------------------------------ 回调鉴权


def test_callback_requires_configured_token(api, monkeypatch):
    # 显式置空，避免开发环境 .env 注入 token 导致环境相关失败。
    _patch_callback_token(monkeypatch, None)
    response = api.post(
        None,
        CALLBACK_PATH.format(job_id=uuid.uuid4()),
        headers={"Authorization": "Bearer anything"},
        content=b"{}",
    )
    assert response.status_code == 503
    assert _error(response)["code"] == "REVIEW_CALLBACK_AUTH_NOT_CONFIGURED"


def test_callback_rejects_invalid_bearer(api, monkeypatch):
    _patch_callback_token(monkeypatch, "known-callback-token")
    response = api.post(
        None,
        CALLBACK_PATH.format(job_id=uuid.uuid4()),
        headers={"Authorization": "Bearer wrong-token"},
        content=b"{}",
    )
    assert response.status_code == 401
    assert _error(response)["code"] == "REVIEW_CALLBACK_AUTH_INVALID"


def test_callback_rejects_invalid_body(api, monkeypatch):
    _patch_callback_token(monkeypatch, "known-callback-token")
    response = api.post(
        None,
        CALLBACK_PATH.format(job_id=uuid.uuid4()),
        headers={"Authorization": "Bearer known-callback-token"},
        content=b"not-json",
    )
    assert response.status_code == 422
    # [以实际实现为准] 服务层 _schema_invalid 使用 EXTERNAL_REVIEW_SCHEMA_INVALID；
    # 文档中 REVIEW_INPUT_INVALID 由 HTTP 适配器映射远端 400 时使用。
    assert _error(response)["code"] == "EXTERNAL_REVIEW_SCHEMA_INVALID"


# ------------------------------------------------------------------ 回调事件


def test_callback_valid_event_is_acknowledged_as_late(
    api, accounts, image_factory, published_model, monkeypatch
):
    """鉴权、event_hash、谱系均合法的迟到事件返回 200 ACK（disposition=late）。

    本地适配器同步完成后 job 已是 succeeded 终态，回调事件只能记录为 late，
    不得改写终态。请求快照 round-trip 由 `ReviewCandidate` 的 None 默认值保证。
    """
    _patch_callback_token(monkeypatch, "known-callback-token")
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=6)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    job_data = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"]
    event = _callback_event(job_data)

    response = api.post(
        None,
        CALLBACK_PATH.format(job_id=job_id),
        headers={"Authorization": "Bearer known-callback-token"},
        json=event,
    )
    assert response.status_code == 200, response.text
    ack = response.json()["data"]
    assert ack["disposition"] == "late"
    assert ack["event_id"] == event["event_id"]
    assert ack["job_id"] == job_id
    assert ack["status"] == "succeeded"


def test_callback_unknown_job_is_not_found(
    api, accounts, image_factory, published_model, monkeypatch
):
    _patch_callback_token(monkeypatch, "known-callback-token")
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=7)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    job_data = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"]

    response = api.post(
        None,
        CALLBACK_PATH.format(job_id=uuid.uuid4()),
        headers={"Authorization": "Bearer known-callback-token"},
        json=_callback_event(job_data),
    )
    assert response.status_code == 404
    assert _error(response)["code"] == "RESOURCE_NOT_FOUND"


def test_callback_records_late_event_and_replays_idempotently(
    api, accounts, image_factory, published_model, monkeypatch
):
    """快照可重建时：迟到事件返回 ACK，重复事件复用原 ACK，同 ID 异内容 409。"""
    _patch_callback_token(monkeypatch, "known-callback-token")
    _task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=0)
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    job_data = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"]
    event = _callback_event(job_data)
    headers = {"Authorization": "Bearer known-callback-token"}


    first = api.post(
        None, CALLBACK_PATH.format(job_id=job_id), headers=headers, json=event
    )
    assert first.status_code == 200, first.text
    ack = first.json()["data"]
    # 本地适配器提交即 succeeded（终态）；迟到事件必须记录并返回 ACK。
    assert ack["disposition"] == "late"
    assert ack["event_id"] == event["event_id"]
    assert ack["status"] == "succeeded"
    assert ack["job_id"] == job_id

    duplicate = api.post(
        None, CALLBACK_PATH.format(job_id=job_id), headers=headers, json=event
    )
    assert duplicate.status_code == 200
    assert duplicate.json()["data"] == ack

    from app.schemas.review_v1 import ReviewCallback, review_callback_hash

    conflicting_event = _callback_event(job_data, status="failed")
    conflicting_event["event_id"] = event["event_id"]
    conflicting = ReviewCallback.model_validate(
        {**conflicting_event, "event_hash": "0" * 64}
    )
    conflicting_event["event_hash"] = review_callback_hash(conflicting)
    conflict = api.post(
        None,
        CALLBACK_PATH.format(job_id=job_id),
        headers=headers,
        json=conflicting_event,
    )
    assert conflict.status_code == 409
    assert _error(conflict)["code"] == "IDEMPOTENCY_PAYLOAD_CONFLICT"


def test_callback_applies_non_terminal_status_transitions(
    api, accounts, image_factory, published_model, monkeypatch
):
    _patch_callback_token(monkeypatch, "known-callback-token")
    task, task_id = _assigned_task(
        api, accounts, image_factory, published_model, index=1
    )
    job_id = _submit(api, "reviewer", task_id).json()["data"]["job_id"]
    job_data = api.get("admin", JOB_PATH.format(job_id=job_id)).json()["data"]
    headers = {"Authorization": "Bearer known-callback-token"}


    for status, disposition in (
        ("pending", "accepted"),
        ("running", "accepted"),
        ("failed", "applied"),
        ("timed_out", "accepted"),
        ("cancelled", "accepted"),
    ):
        _set_job_status(job_id, "submitted")
        event = _callback_event(job_data, status=status)
        response = api.post(
            None, CALLBACK_PATH.format(job_id=job_id), headers=headers, json=event
        )
        assert response.status_code == 200, (status, response.text)
        ack = response.json()["data"]
        assert ack["status"] == status
        assert ack["disposition"] == disposition
        stored, _error_code = _job_status(job_id)
        assert stored == status

    # succeeded 事件会推进任务状态并加锁版本；job 仍保持 succeeded。
    _set_job_status(job_id, "submitted")
    event = _callback_event(job_data, status="succeeded")
    response = api.post(
        None, CALLBACK_PATH.format(job_id=job_id), headers=headers, json=event
    )
    assert response.status_code == 200, response.text
    ack = response.json()["data"]
    assert ack["disposition"] == "applied"
    assert ack["status"] == "succeeded"
    stored, _error_code = _job_status(job_id)
    assert stored == "succeeded"

    detail = api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]
    assert detail["status"] == "REVIEWING"
    assert detail["lock_version"] == task["lock_version"] + 1


# ------------------------------------------------------------------ 任务状态机


def test_submit_rejects_completed_task(
    api, accounts, image_factory, published_model
):
    task, task_id = _assigned_task(api, accounts, image_factory, published_model, index=0)
    started = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/start",
        json={"expected_lock_version": task["lock_version"]},
        headers={"Idempotency-Key": _key("start")},
    )
    assert started.status_code == 200, started.text
    detail = api.get("reviewer", f"/api/v1/tasks/{task_id}").json()["data"]
    confirmed = api.post(
        "reviewer",
        f"/api/v1/tasks/{task_id}/confirm",
        json={
            "outcome": "unable_to_determine",
            "reason": "外部复核状态机测试",
            "expected_lock_version": detail["lock_version"],
            "asset_version_id": started.json()["data"]["current_asset_version_id"],
            "parent_attempt_id": detail["current_attempt_id"],
            "add_to_sample": False,
        },
        headers={"Idempotency-Key": _key("confirm")},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["data"]["status"] == "COMPLETED"

    # 任务已离开 REVIEW_QUEUED/REVIEWING；admin 用新幂等键提交必须被状态机拒绝。
    conflict = _submit(api, "admin", task_id)
    assert conflict.status_code == 409
    error = _error(conflict)
    assert error["code"] == "TASK_STATE_CONFLICT"
    assert error["details"]["current_status"] == "COMPLETED"


# ------------------------------------------------------------------ OpenAPI


def test_openapi_mounts_external_review_routes(api):
    response = api.get(None, "/api/v1/openapi.json")
    assert response.status_code == 200, response.text
    paths = response.json()["paths"]
    assert "/api/v1/tasks/{task_id}/external-review-jobs" in paths
    assert "/api/v1/external-review-jobs/{job_id}" in paths
    assert "/api/v1/external-review-jobs/{job_id}/cancel" in paths
    assert "/api/v1/integrations/review-jobs/{job_id}/callback" in paths

# ------------------------------------------------------------------ 快照回归


def test_request_snapshot_roundtrips_null_candidate_fields():
    """回归：请求快照 `exclude_none` 序列化后必须能重建，null 候选字段保持 None。

    修复前 `ReviewCandidate.margin` / `similarity_score` 无默认值，被
    `model_dump(exclude_none=True)` 删除后 `model_validate` 报缺失，导致取消与
    回调在 adapter 调用前 409；修复后字段缺省按 None 解释。
    """
    from datetime import datetime, timedelta, timezone

    from app.schemas.review_v1 import (
        REVIEW_SCHEMA_VERSION,
        ReviewAssetReference,
        ReviewAssetVersion,
        ReviewAttemptContext,
        ReviewCandidate,
        ReviewCapabilities,
        ReviewJob,
        ReviewRecognition,
        ReviewRequest,
        ReviewTaskContext,
    )

    now = datetime.now(timezone.utc)
    request = ReviewRequest(
        schema_version=REVIEW_SCHEMA_VERSION,
        job=ReviewJob(
            job_id=uuid.uuid4(),
            request_id=uuid.uuid4(),
            idempotency_key="snapshot-roundtrip",
            request_hash="a" * 64,
            submitted_at=now,
            deadline_at=now + timedelta(minutes=5),
        ),
        task=ReviewTaskContext(
            task_id=uuid.uuid4(), status_snapshot="REVIEW_QUEUED", lock_version=0
        ),
        attempt=ReviewAttemptContext(
            attempt_id=uuid.uuid4(), sequence_no=1, trigger_type="initial"
        ),
        asset_version=ReviewAssetVersion(
            version_id=uuid.uuid4(), content_sha256="b" * 64
        ),
        assets=[
            ReviewAssetReference(
                asset_id=uuid.uuid4(),
                role="original",
                sha256="b" * 64,
                byte_size=1,
                media_type="image/png",
                width=1,
                height=1,
            )
        ],
        capabilities=ReviewCapabilities(),
        recognition=ReviewRecognition(
            candidates=[
                ReviewCandidate(
                    pattern_id=uuid.uuid4(),
                    code="candidate-1",
                    name="候选",
                    rank=1,
                    distance=1.0,
                    distance_squared=1.0,
                    margin=None,
                    similarity_score=None,
                    gate_passed=True,
                    model_version="m1",
                    config_version="c1",
                    threshold_version="t1",
                )
            ]
        ),
    )

    snapshot = request.model_dump(mode="json", exclude_none=True)
    raw_candidate = snapshot["recognition"]["candidates"][0]
    assert "margin" not in raw_candidate
    assert "similarity_score" not in raw_candidate

    rebuilt = ReviewRequest.model_validate(snapshot)
    candidate = rebuilt.recognition.candidates[0]
    assert candidate.margin is None
    assert candidate.similarity_score is None