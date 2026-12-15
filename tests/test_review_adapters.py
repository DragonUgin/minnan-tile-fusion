"""外部复核适配器测试。

LocalReviewAdapter 覆盖内存契约；HttpReviewAdapter 通过 httpx.MockTransport
注入可控 HTTP 边界，验证真实请求编码、响应解析、重试与错误映射
（不依赖本机网络栈或外部服务）。
"""
from __future__ import annotations

import asyncio
import json
import types
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.core.errors import AppError
from app.schemas.review_v1 import (
    ReviewAccepted,
    ReviewAssetReference,
    ReviewAssetVersion,
    ReviewAttemptContext,
    ReviewCapabilities,
    ReviewJob,
    ReviewRecognition,
    ReviewRequest,
    ReviewTaskContext,
    ReviewWarning,
)
from app.services.review_adapters import (
    HttpReviewAdapter,
    LocalReviewAdapter,
    review_adapter_from_settings,
)

SCHEMA = "review.v1"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def make_request(
    *, key: str = "job-key-1", job_id: uuid.UUID | None = None, hash_char: str = "a"
) -> ReviewRequest:
    now = _now()
    return ReviewRequest(
        schema_version=SCHEMA,
        job=ReviewJob(
            job_id=job_id or uuid.uuid4(),
            request_id=uuid.uuid4(),
            idempotency_key=key,
            request_hash=hash_char * 64,
            submitted_at=now,
            deadline_at=now + timedelta(minutes=5),
            attempt_number=0,
        ),
        task=ReviewTaskContext(
            task_id=uuid.uuid4(), status_snapshot="REVIEW_QUEUED", lock_version=2, priority=0
        ),
        attempt=ReviewAttemptContext(
            attempt_id=uuid.uuid4(), sequence_no=1, trigger_type="initial"
        ),
        asset_version=ReviewAssetVersion(
            version_id=uuid.uuid4(), content_sha256="b" * 64, operation_chain=[]
        ),
        assets=[
            ReviewAssetReference(
                asset_id=uuid.uuid4(),
                role="original",
                sha256="b" * 64,
                byte_size=1024,
                media_type="image/png",
                width=192,
                height=192,
            )
        ],
        capabilities=ReviewCapabilities(),
        recognition=ReviewRecognition(
            warnings=[ReviewWarning(code="QUALITY_BLUR_SUSPECTED", message="模糊")]
        ),
    )


# ---------------------------------------------------------- LocalReviewAdapter


def test_local_adapter_submit_and_status_roundtrip():
    adapter = LocalReviewAdapter()
    request = make_request()
    accepted = asyncio.run(adapter.submit(request))
    assert isinstance(accepted, ReviewAccepted)
    assert accepted.status == "succeeded"
    assert accepted.result is not None
    assert accepted.result.warnings[0].code == "QUALITY_BLUR_SUSPECTED"

    status = asyncio.run(adapter.get_status(request))
    assert status.job_id == request.job.job_id
    assert status.task_id == request.task.task_id
    assert status.attempt_id == request.attempt.attempt_id
    assert status.status == "succeeded"


def test_local_adapter_is_idempotent_and_rejects_payload_conflict():
    adapter = LocalReviewAdapter()
    request = make_request()
    first = asyncio.run(adapter.submit(request))
    second = asyncio.run(adapter.submit(request))
    assert second.job_id == first.job_id
    assert second.accepted_at == first.accepted_at

    conflicting = request.model_copy(
        update={"job": request.job.model_copy(update={"request_hash": "c" * 64})}
    )
    with pytest.raises(AppError) as exc:
        asyncio.run(adapter.submit(conflicting))
    assert exc.value.code == "IDEMPOTENCY_PAYLOAD_CONFLICT"


def test_local_adapter_unknown_job_and_lock_conflict():
    adapter = LocalReviewAdapter()
    request = make_request()
    with pytest.raises(AppError) as missing:
        asyncio.run(adapter.get_status(request))
    assert missing.value.code == "RESOURCE_NOT_FOUND"

    asyncio.run(adapter.submit(request))
    with pytest.raises(AppError) as lock:
        asyncio.run(adapter.cancel(request, expected_lock_version=99))
    assert lock.value.code == "LOCK_VERSION_CONFLICT"

    accepted = asyncio.run(
        adapter.cancel(request, expected_lock_version=request.task.lock_version)
    )
    assert accepted.job_id == request.job.job_id


def test_local_adapter_health_and_bounds():
    adapter = LocalReviewAdapter(max_jobs=2)
    assert asyncio.run(adapter.health()).status == "ok"
    asyncio.run(adapter.submit(make_request(key="k1")))
    asyncio.run(adapter.submit(make_request(key="k2")))
    asyncio.run(adapter.submit(make_request(key="k3")))
    with pytest.raises(ValueError):
        LocalReviewAdapter(0)
    with pytest.raises(ValueError):
        LocalReviewAdapter(True)


# ----------------------------------------------------------- HttpReviewAdapter


def _accepted_payload(payload: dict, *, status: str = "submitted") -> dict:
    job = payload["job"]
    return {
        "schema_version": SCHEMA,
        "job_id": job["job_id"],
        "request_id": job["request_id"],
        "idempotency_key": job["idempotency_key"],
        "request_hash": job["request_hash"],
        "status": status,
        "accepted_at": _now().isoformat(),
        "result": None,
    }


def _status_payload(payload: dict, *, status: str = "succeeded") -> dict:
    job = payload["job"]
    return {
        "schema_version": SCHEMA,
        "job_id": job["job_id"],
        "request_id": job["request_id"],
        "idempotency_key": job["idempotency_key"],
        "request_hash": job["request_hash"],
        "task_id": payload["task"]["task_id"],
        "attempt_id": payload["attempt"]["attempt_id"],
        "status": status,
        "result": None,
        "error": None,
        "updated_at": _now().isoformat(),
    }


def _install_transport(monkeypatch, handler) -> list[httpx.Request]:
    """把 HttpReviewAdapter 的 httpx 依赖替换为 MockTransport 边界。"""
    calls: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    module = types.SimpleNamespace(
        Timeout=httpx.Timeout,
        TimeoutException=httpx.TimeoutException,
        NetworkError=httpx.NetworkError,
        RequestError=httpx.RequestError,
        AsyncClient=lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(wrapped), **kwargs
        ),
    )
    monkeypatch.setattr(
        HttpReviewAdapter, "_load_httpx", staticmethod(lambda: module)
    )
    return calls


def _http_adapter(**overrides) -> HttpReviewAdapter:
    options = {
        "http_review_enabled": True,
        "http_review_base_url": "http://127.0.0.1:12345",
        "http_review_allowed_hosts": ["127.0.0.1:12345"],
        "http_review_connect_timeout_ms": 2000,
        "http_review_read_timeout_ms": 2000,
        "http_review_total_timeout_ms": 5000,
        "http_review_max_retries": 1,
        "http_review_retry_initial_ms": 1,
        "http_review_retry_max_ms": 2,
        "env": "development",
    }
    options.update(overrides)
    return HttpReviewAdapter(**options)


def test_http_adapter_is_disabled_by_default():
    adapter = HttpReviewAdapter()
    with pytest.raises(AppError) as exc:
        asyncio.run(adapter.health())
    assert exc.value.code == "EXTERNAL_REVIEW_DISABLED"
    assert exc.value.status_code == 503


def test_http_adapter_submits_and_reads_status(monkeypatch):
    state: dict[str, dict] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"schema_version": SCHEMA, "status": "ok"})
        if request.method == "GET":
            return httpx.Response(200, json=_status_payload(state["last"]))
        payload = json.loads(request.content or b"{}")
        state["last"] = payload
        return httpx.Response(202, json=_accepted_payload(payload))

    calls = _install_transport(monkeypatch, handler)
    adapter = _http_adapter()
    request = make_request()

    accepted = asyncio.run(adapter.submit(request))
    assert accepted.status == "submitted"
    assert calls[0].method == "POST"
    assert calls[0].url.path == "/review/v1/jobs"
    assert json.loads(calls[0].content)["job"]["attempt_number"] == 0

    status = asyncio.run(adapter.get_status(request))
    assert status.status == "succeeded"
    assert status.task_id == request.task.task_id

    assert asyncio.run(adapter.health()).status == "ok"


def test_http_adapter_maps_server_errors_and_retries(monkeypatch):
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(503, json={"error": "boom"})

    _install_transport(monkeypatch, handler)
    with pytest.raises(AppError) as exc:
        asyncio.run(_http_adapter().submit(make_request()))
    assert exc.value.code == "EXTERNAL_REVIEW_UNAVAILABLE"
    assert attempts["count"] == 2  # 首次 + 1 次重试

    def conflict(request: httpx.Request) -> httpx.Response:
        return httpx.Response(409, json={"error": "conflict"})

    _install_transport(monkeypatch, conflict)
    with pytest.raises(AppError) as rejected:
        asyncio.run(_http_adapter().submit(make_request()))
    assert rejected.value.code == "TASK_STATE_CONFLICT"
    assert rejected.value.status_code == 409


def test_http_adapter_rejects_schema_mismatch(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"unexpected": True})

    _install_transport(monkeypatch, handler)
    with pytest.raises(AppError) as exc:
        asyncio.run(_http_adapter().submit(make_request()))
    assert exc.value.code == "EXTERNAL_REVIEW_SCHEMA_INVALID"
    assert exc.value.status_code == 422


def test_http_adapter_rejects_mismatched_job_lineage(monkeypatch):
    other = make_request(key="other-key", hash_char="d")

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content or b"{}")
        payload["job"] = other.job.model_dump(mode="json")
        return httpx.Response(202, json=_accepted_payload(payload))

    _install_transport(monkeypatch, handler)
    with pytest.raises(AppError) as exc:
        asyncio.run(_http_adapter().submit(make_request()))
    assert exc.value.code == "EXTERNAL_REVIEW_SCHEMA_INVALID"


def test_http_adapter_treats_network_error_as_unavailable(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    _install_transport(monkeypatch, handler)
    with pytest.raises(AppError) as exc:
        asyncio.run(_http_adapter().submit(make_request()))
    assert exc.value.code == "EXTERNAL_REVIEW_UNAVAILABLE"


@pytest.mark.parametrize(
    "overrides",
    [
        {"http_review_base_url": "file:///tmp/review"},
        {"http_review_allowed_hosts": ["example.com:443"]},
        {"http_review_max_retries": 99},
        {"http_review_total_timeout_ms": 0},
    ],
)
def test_http_adapter_rejects_unsafe_configuration(monkeypatch, overrides):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"schema_version": SCHEMA, "status": "ok"})

    _install_transport(monkeypatch, handler)
    with pytest.raises(AppError) as exc:
        adapter = _http_adapter(**overrides)
        asyncio.run(adapter.health())
    assert exc.value.code in {
        "EXTERNAL_REVIEW_CONFIG_INVALID",
        "EXTERNAL_REVIEW_UNAVAILABLE",
        "EXTERNAL_REVIEW_TIMEOUT",
    }


def test_http_adapter_rejects_expired_job_deadline(monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("过期 job 不应发出网络请求")

    _install_transport(monkeypatch, handler)
    request = make_request()
    expired = request.model_copy(
        update={
            "job": request.job.model_copy(
                update={
                    "submitted_at": _now() - timedelta(minutes=10),
                    "deadline_at": _now() - timedelta(minutes=5),
                }
            )
        }
    )
    with pytest.raises(AppError) as exc:
        asyncio.run(_http_adapter().submit(expired))
    assert exc.value.code == "EXTERNAL_REVIEW_TIMEOUT"


def test_review_adapter_factory_selects_implementation_by_settings():
    class _Settings:
        http_review_enabled = False
        http_review_base_url = ""
        http_review_allowed_hosts: list[str] = []
        env = "testing"

    assert isinstance(review_adapter_from_settings(_Settings()), LocalReviewAdapter)

    class _HttpSettings:
        http_review_enabled = True
        http_review_base_url = "http://127.0.0.1:12345"
        http_review_allowed_hosts = ["127.0.0.1:12345"]
        env = "testing"

    assert isinstance(review_adapter_from_settings(_HttpSettings()), HttpReviewAdapter)