"""本地与外部 HTTP 复核适配器；不访问数据库，也不执行人工确权。"""
from __future__ import annotations

import asyncio
import copy
import importlib
import ipaddress
import random
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, TypeVar
from urllib.parse import unquote, urlsplit
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from app.core.errors import AppError
from app.schemas.review_v1 import (
    REVIEW_SCHEMA_VERSION,
    ReviewAccepted,
    ReviewCallbackTarget,
    ReviewHealth,
    ReviewRequest,
    ReviewResult,
    ReviewStatus,
)

RetryGuard = Callable[[ReviewRequest], bool]
_ResponseModel = TypeVar("_ResponseModel", bound=BaseModel)
_RETRYABLE_STATUS = {408, 429, 502, 503, 504}
_MAX_RESPONSE_BYTES = 4 * 1024 * 1024


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _disabled() -> AppError:
    return AppError(503, "EXTERNAL_REVIEW_DISABLED", "HTTP外部复核未启用")


def _config_error(message: str) -> AppError:
    return AppError(503, "EXTERNAL_REVIEW_CONFIG_INVALID", message)


def _schema_error(message: str = "外部复核响应不符合review.v1契约") -> AppError:
    return AppError(422, "EXTERNAL_REVIEW_SCHEMA_INVALID", message)


def _unavailable(message: str = "外部复核服务暂不可用") -> AppError:
    return AppError(503, "EXTERNAL_REVIEW_UNAVAILABLE", message)


def _timeout(message: str = "外部复核请求超时") -> AppError:
    return AppError(504, "EXTERNAL_REVIEW_TIMEOUT", message)


@dataclass
class _LocalJob:
    request: ReviewRequest
    status: ReviewStatus
    accepted_at: datetime


class LocalReviewAdapter:
    """有界内存实现；同步生成建议，但不触碰任务 final 状态。"""

    def __init__(self, max_jobs: int = 1024) -> None:
        if isinstance(max_jobs, bool) or not isinstance(max_jobs, int) or not 1 <= max_jobs <= 100_000:
            raise ValueError("max_jobs must be between 1 and 100000")
        self._max_jobs = max_jobs
        self._jobs: OrderedDict[str, _LocalJob] = OrderedDict()
        self._job_ids_by_key: dict[str, str] = {}

    async def submit(
        self, request: ReviewRequest, retry_guard: RetryGuard | None = None
    ) -> ReviewAccepted:
        del retry_guard  # 本地同步执行没有网络重试。
        job_id = str(request.job.job_id)
        key = request.job.idempotency_key
        entry = self._jobs.get(job_id)
        keyed_job_id = self._job_ids_by_key.get(key)
        if entry is not None and keyed_job_id is not None and keyed_job_id != job_id:
            raise self._idempotency_conflict()
        if entry is None and keyed_job_id is not None:
            entry = self._jobs.get(keyed_job_id)
        if entry is not None:
            self._check_matching_payload(entry, request)
            self._jobs.move_to_end(str(entry.request.job.job_id))
            return self._accepted(entry)

        now = _utc_now()
        recognition = request.recognition
        result = ReviewResult(
            schema_version=REVIEW_SCHEMA_VERSION,
            job_id=request.job.job_id,
            request_id=request.job.request_id,
            idempotency_key=key,
            request_hash=request.job.request_hash,
            status="succeeded",
            attempt_id=request.attempt.attempt_id,
            task_id=request.task.task_id,
            candidates=copy.deepcopy(recognition.candidates) if recognition else [],
            quality=copy.deepcopy(recognition.quality) if recognition else {},
            perspective_suggestions=[],
            artifacts=[],
            warnings=copy.deepcopy(recognition.warnings) if recognition else [],
            diagnostics=copy.deepcopy(recognition.diagnostics) if recognition else {},
            completed_at=now,
        )
        status = ReviewStatus(
            schema_version=REVIEW_SCHEMA_VERSION,
            job_id=request.job.job_id,
            request_id=request.job.request_id,
            idempotency_key=key,
            request_hash=request.job.request_hash,
            task_id=request.task.task_id,
            attempt_id=request.attempt.attempt_id,
            status="succeeded",
            result=result,
            error=None,
            updated_at=now,
        )
        entry = _LocalJob(request=request.model_copy(deep=True), status=status, accepted_at=now)
        while len(self._jobs) >= self._max_jobs:
            _, evicted = self._jobs.popitem(last=False)
            evicted_id = str(evicted.request.job.job_id)
            evicted_key = evicted.request.job.idempotency_key
            if self._job_ids_by_key.get(evicted_key) == evicted_id:
                self._job_ids_by_key.pop(evicted_key, None)
        self._jobs[job_id] = entry
        self._job_ids_by_key[key] = job_id
        return self._accepted(entry)

    async def get_status(self, request: ReviewRequest) -> ReviewStatus:
        entry = self._entry_for(request)
        self._jobs.move_to_end(str(entry.request.job.job_id))
        return entry.status.model_copy(deep=True)

    async def cancel(
        self, request: ReviewRequest, expected_lock_version: int
    ) -> ReviewAccepted:
        entry = self._entry_for(request)
        if expected_lock_version != request.task.lock_version:
            raise AppError(409, "LOCK_VERSION_CONFLICT", "任务锁版本已变化")
        # 本地 submit 已同步完成；迟到取消只返回当前状态，不改写结果。
        self._jobs.move_to_end(str(entry.request.job.job_id))
        return self._accepted(entry)

    async def health(self) -> ReviewHealth:
        return ReviewHealth(schema_version=REVIEW_SCHEMA_VERSION, status="ok")

    def _entry_for(self, request: ReviewRequest) -> _LocalJob:
        entry = self._jobs.get(str(request.job.job_id))
        if entry is None:
            raise AppError(404, "RESOURCE_NOT_FOUND", "复核任务不存在或不可见")
        self._check_matching_payload(entry, request)
        return entry

    @staticmethod
    def _check_matching_payload(entry: _LocalJob, request: ReviewRequest) -> None:
        original = entry.request.job
        if original.request_hash != request.job.request_hash:
            raise LocalReviewAdapter._idempotency_conflict()
        if original.job_id == request.job.job_id and original.idempotency_key != request.job.idempotency_key:
            raise LocalReviewAdapter._idempotency_conflict()

    @staticmethod
    def _idempotency_conflict() -> AppError:
        return AppError(
            409,
            "IDEMPOTENCY_PAYLOAD_CONFLICT",
            "同一幂等键或复核job对应了不同请求内容",
        )

    @staticmethod
    def _accepted(entry: _LocalJob) -> ReviewAccepted:
        status = entry.status
        return ReviewAccepted(
            schema_version=REVIEW_SCHEMA_VERSION,
            job_id=status.job_id,
            request_id=status.request_id,
            idempotency_key=status.idempotency_key,
            request_hash=status.request_hash,
            status=status.status,
            accepted_at=entry.accepted_at,
            result=status.result.model_copy(deep=True) if status.result else None,
        )


class HttpReviewAdapter:
    """默认关闭的 HTTP 适配器；httpx 仅在实际启用时延迟导入。"""

    def __init__(
        self,
        settings: Any | None = None,
        *,
        http_review_enabled: bool | None = None,
        http_review_base_url: str | None = None,
        http_review_allowed_hosts: Iterable[str] | str | None = None,
        http_review_connect_timeout_ms: int | None = None,
        http_review_read_timeout_ms: int | None = None,
        http_review_total_timeout_ms: int | None = None,
        http_review_max_retries: int | None = None,
        http_review_retry_initial_ms: int | None = None,
        http_review_retry_max_ms: int | None = None,
        env: str | None = None,
    ) -> None:
        self._enabled = self._option(settings, "http_review_enabled", http_review_enabled, False)
        self._base_url = self._option(
            settings, "http_review_base_url", http_review_base_url, ""
        )
        hosts = self._option(
            settings, "http_review_allowed_hosts", http_review_allowed_hosts, ()
        )
        if isinstance(hosts, str):
            hosts = hosts.split(",")
        self._allowed_hosts = tuple(hosts or ())
        self._env = env or getattr(settings, "env", "development")
        self._connect_timeout_ms = self._bounded_int(
            self._option(settings, "http_review_connect_timeout_ms", http_review_connect_timeout_ms, 1000),
            "http_review_connect_timeout_ms", 1, 120_000,
        )
        self._read_timeout_ms = self._bounded_int(
            self._option(settings, "http_review_read_timeout_ms", http_review_read_timeout_ms, 5000),
            "http_review_read_timeout_ms", 1, 600_000,
        )
        self._total_timeout_ms = self._bounded_int(
            self._option(settings, "http_review_total_timeout_ms", http_review_total_timeout_ms, 30_000),
            "http_review_total_timeout_ms", 1, 600_000,
        )
        self._max_retries = self._bounded_int(
            self._option(settings, "http_review_max_retries", http_review_max_retries, 2),
            "http_review_max_retries", 0, 10,
        )
        self._retry_initial_ms = self._bounded_int(
            self._option(settings, "http_review_retry_initial_ms", http_review_retry_initial_ms, 100),
            "http_review_retry_initial_ms", 0, 60_000,
        )
        self._retry_max_ms = self._bounded_int(
            self._option(settings, "http_review_retry_max_ms", http_review_retry_max_ms, 1000),
            "http_review_retry_max_ms", 0, 120_000,
        )

    @staticmethod
    def _option(settings: Any | None, name: str, override: Any, default: Any) -> Any:
        return getattr(settings, name, default) if override is None else override

    @staticmethod
    def _bounded_int(value: Any, name: str, minimum: int, maximum: int) -> int:
        if isinstance(value, bool):
            raise _config_error(f"{name}配置无效")
        try:
            parsed = int(value)
        except (TypeError, ValueError):
            raise _config_error(f"{name}配置无效") from None
        if not minimum <= parsed <= maximum:
            raise _config_error(f"{name}配置超出允许范围")
        return parsed

    async def submit(
        self, request: ReviewRequest, retry_guard: RetryGuard | None = None
    ) -> ReviewAccepted:
        accepted = await self._execute(
            request=request,
            method="POST",
            path="/review/v1/jobs",
            response_model=ReviewAccepted,
            retry_guard=retry_guard,
            body_for_attempt=lambda current: current.model_dump(mode="json"),
        )
        self._validate_accepted(accepted, request)
        return accepted

    async def get_status(self, request: ReviewRequest) -> ReviewStatus:
        status = await self._execute(
            request=request,
            method="GET",
            path=f"/review/v1/jobs/{request.job.job_id}",
            response_model=ReviewStatus,
            retry_guard=None,
            body_for_attempt=None,
        )
        self._validate_status(status, request)
        return status

    async def cancel(
        self, request: ReviewRequest, expected_lock_version: int
    ) -> ReviewAccepted:
        accepted = await self._execute(
            request=request,
            method="POST",
            path=f"/review/v1/jobs/{request.job.job_id}/cancel",
            response_model=ReviewAccepted,
            retry_guard=None,
            body_for_attempt=lambda current: {
                "schema_version": REVIEW_SCHEMA_VERSION,
                "expected_lock_version": expected_lock_version,
            },
        )
        self._validate_accepted(accepted, request)
        return accepted

    async def health(self) -> ReviewHealth:
        return await self._execute(
            request=None,
            method="GET",
            path="/review/v1/health",
            response_model=ReviewHealth,
            retry_guard=None,
            body_for_attempt=None,
        )

    async def _execute(
        self,
        *,
        request: ReviewRequest | None,
        method: str,
        path: str,
        response_model: type[_ResponseModel],
        retry_guard: RetryGuard | None,
        body_for_attempt: Callable[[ReviewRequest], dict[str, Any]] | None,
    ) -> _ResponseModel:
        self._ensure_enabled()
        httpx = self._load_httpx()
        self._validate_base_url()
        if request is not None:
            self._validate_request_urls(request)
        timeout_seconds = self._total_timeout(request)
        try:
            return await asyncio.wait_for(
                self._attempts(
                    httpx=httpx,
                    request=request,
                    method=method,
                    path=path,
                    response_model=response_model,
                    retry_guard=retry_guard,
                    body_for_attempt=body_for_attempt,
                ),
                timeout=timeout_seconds,
            )
        except TimeoutError:
            raise _timeout() from None

    def _ensure_enabled(self) -> None:
        if not self._enabled:
            raise _disabled()

    @staticmethod
    def _load_httpx() -> Any:
        try:
            return importlib.import_module("httpx")
        except ImportError:
            raise AppError(
                503,
                "EXTERNAL_REVIEW_DEPENDENCY_MISSING",
                "HTTP外部复核已启用，但缺少httpx运行依赖，请先在运行环境安装httpx",
            ) from None

    def _total_timeout(self, request: ReviewRequest | None) -> float:
        seconds = self._total_timeout_ms / 1000.0
        if request is not None:
            job_seconds = (request.job.deadline_at - _utc_now()).total_seconds()
            seconds = min(seconds, job_seconds)
        if seconds <= 0:
            raise _timeout("外部复核请求已超过job deadline")
        return seconds

    async def _attempts(
        self,
        *,
        httpx: Any,
        request: ReviewRequest | None,
        method: str,
        path: str,
        response_model: type[_ResponseModel],
        retry_guard: RetryGuard | None,
        body_for_attempt: Callable[[ReviewRequest], dict[str, Any]] | None,
    ) -> _ResponseModel:
        timeout = httpx.Timeout(
            connect=self._connect_timeout_ms / 1000.0,
            read=self._read_timeout_ms / 1000.0,
            write=self._read_timeout_ms / 1000.0,
            pool=self._connect_timeout_ms / 1000.0,
        )
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            for retry_number in range(self._max_retries + 1):
                current = self._request_for_attempt(request, retry_number)
                if retry_number:
                    await self._retry_delay(retry_number)
                    if retry_guard is not None and current is not None and not retry_guard(current):
                        raise AppError(409, "TASK_STATE_CONFLICT", "任务状态已变化，停止外部复核重试")
                headers = self._headers(current, retry_number)
                body = body_for_attempt(current) if body_for_attempt is not None and current else None
                try:
                    response = await client.request(
                        method, self._base_url.rstrip("/") + path, headers=headers, json=body
                    )
                except httpx.TimeoutException:
                    if retry_number < self._max_retries:
                        continue
                    raise _timeout() from None
                except httpx.NetworkError:
                    if retry_number < self._max_retries:
                        continue
                    raise _unavailable() from None
                except httpx.RequestError:
                    raise _unavailable("外部复核网络请求失败") from None

                if response.status_code in _RETRYABLE_STATUS:
                    if retry_number < self._max_retries:
                        continue
                    if response.status_code in {408, 504}:
                        raise _timeout()
                    raise _unavailable()
                if 400 <= response.status_code < 500:
                    raise self._client_error(response.status_code)
                if not 200 <= response.status_code < 300:
                    raise _unavailable("外部复核服务返回了不可处理的响应")
                return self._parse_response(response, response_model)
        raise _unavailable()  # 仅供类型收窄；循环必有返回或异常。

    @staticmethod
    def _request_for_attempt(
        request: ReviewRequest | None, retry_number: int
    ) -> ReviewRequest | None:
        if request is None:
            return None
        job = request.job.model_copy(
            update={"attempt_number": request.job.attempt_number + retry_number}
        )
        return request.model_copy(update={"job": job})

    @staticmethod
    def _headers(request: ReviewRequest | None, retry_number: int) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "X-Transport-Request-ID": str(uuid4()),
            "X-Transport-Attempt": str(retry_number + 1),
        }
        if request is not None:
            headers.update(
                {
                    "X-Request-ID": str(request.job.request_id),
                    "Idempotency-Key": request.job.idempotency_key,
                    "X-Request-Hash": request.job.request_hash,
                    "X-Attempt-Number": str(request.job.attempt_number),
                }
            )
        return headers

    async def _retry_delay(self, retry_number: int) -> None:
        base_ms = min(
            self._retry_max_ms, self._retry_initial_ms * (2 ** (retry_number - 1))
        )
        # 仅用于重试抖动，不涉及安全随机性。
        jitter_ms = random.uniform(0.0, min(50.0, base_ms * 0.1)) if base_ms else 0.0  # noqa: S311
        await asyncio.sleep((base_ms + jitter_ms) / 1000.0)

    @staticmethod
    def _client_error(status_code: int) -> AppError:
        mapping = {
            400: (400, "REVIEW_INPUT_INVALID", "外部复核请求无效"),
            401: (401, "EXTERNAL_REVIEW_AUTH_FAILED", "外部复核鉴权失败"),
            403: (403, "EXTERNAL_REVIEW_AUTH_FAILED", "外部复核鉴权被拒绝"),
            404: (404, "RESOURCE_NOT_FOUND", "外部复核任务不存在或不可见"),
            409: (409, "TASK_STATE_CONFLICT", "外部复核job或任务状态冲突"),
            422: (422, "EXTERNAL_REVIEW_SCHEMA_INVALID", "外部复核请求schema无效"),
        }
        status, code, message = mapping.get(
            status_code,
            (status_code, "EXTERNAL_REVIEW_REQUEST_REJECTED", "外部复核服务拒绝了请求"),
        )
        return AppError(status, code, message)

    @staticmethod
    def _parse_response(
        response: Any, response_model: type[_ResponseModel]
    ) -> _ResponseModel:
        try:
            if len(response.content) > _MAX_RESPONSE_BYTES:
                raise ValueError("response too large")
            payload = response.json()
            return response_model.model_validate(payload)
        except (ValidationError, ValueError, RuntimeError, UnicodeError):
            raise _schema_error() from None

    @staticmethod
    def _validate_accepted(accepted: ReviewAccepted, request: ReviewRequest) -> None:
        HttpReviewAdapter._validate_job_fields(accepted, request)
        if accepted.result is not None:
            HttpReviewAdapter._validate_result(accepted.result, request)

    @staticmethod
    def _validate_status(status: ReviewStatus, request: ReviewRequest) -> None:
        HttpReviewAdapter._validate_job_fields(status, request)
        if str(status.task_id) != str(request.task.task_id) or str(status.attempt_id) != str(
            request.attempt.attempt_id
        ):
            raise _schema_error("外部复核响应的task或attempt谱系不匹配")
        if status.result is not None:
            HttpReviewAdapter._validate_result(status.result, request)

    @staticmethod
    def _validate_job_fields(response: Any, request: ReviewRequest) -> None:
        expected = request.job
        if any(
            (
                str(response.job_id) != str(expected.job_id),
                str(response.request_id) != str(expected.request_id),
                response.idempotency_key != expected.idempotency_key,
                response.request_hash != expected.request_hash,
            )
        ):
            raise _schema_error("外部复核响应的job/request/idempotency/hash谱系不匹配")

    @staticmethod
    def _validate_result(result: ReviewResult, request: ReviewRequest) -> None:
        HttpReviewAdapter._validate_job_fields(result, request)
        if str(result.task_id) != str(request.task.task_id) or str(result.attempt_id) != str(
            request.attempt.attempt_id
        ):
            raise _schema_error("外部复核结果的task或attempt谱系不匹配")

    def _validate_base_url(self) -> None:
        self._base_url = self._validate_url(
            self._base_url, request_url=False, require_clean_base=True
        )

    def _validate_request_urls(self, request: ReviewRequest) -> None:
        callback: ReviewCallbackTarget | None = request.callback
        if callback is not None:
            self._validate_url(callback.callback_url, request_url=True)
        for asset in request.assets:
            if asset.download_url is not None:
                self._validate_url(asset.download_url, request_url=True)

    def _validate_url(
        self, url: Any, *, request_url: bool, require_clean_base: bool = False
    ) -> str:
        def invalid(message: str) -> AppError:
            if request_url:
                return AppError(400, "REVIEW_INPUT_INVALID", message)
            return _config_error(message)

        if not isinstance(url, str) or not url or len(url) > 2048:
            raise invalid("外部复核URL缺失或超长")
        if any(ord(character) < 32 for character in url):
            raise invalid("外部复核URL包含非法控制字符")
        try:
            parsed = urlsplit(url)
            host = parsed.hostname
            port = parsed.port
        except ValueError:
            raise invalid("外部复核URL格式无效") from None
        if parsed.scheme not in {"https", "http"} or not host:
            raise invalid("外部复核仅允许受控HTTP(S) URL，禁止file或本地路径")
        if parsed.username is not None or parsed.password is not None:
            raise invalid("外部复核URL禁止内嵌凭证")
        if parsed.fragment or (require_clean_base and parsed.query):
            raise invalid("外部复核基础URL禁止query或fragment")
        decoded_path = unquote(parsed.path)
        if "\\" in decoded_path or any(part == ".." for part in decoded_path.split("/")):
            raise invalid("外部复核URL路径不安全")
        host = host.lower()
        effective_port = port or (443 if parsed.scheme == "https" else 80)
        if parsed.scheme == "http":
            if self._env not in {"development", "testing"} or not self._loopback(host):
                raise invalid("明文HTTP仅允许development/testing环境的loopback地址")
        if not self._host_allowed(host, effective_port, invalid):
            raise invalid("外部复核URL host或port不在严格allowlist中")
        return url

    def _host_allowed(self, host: str, port: int, invalid: Callable[[str], AppError]) -> bool:
        for raw_entry in self._allowed_hosts:
            try:
                allowed_host, allowed_port = self._parse_allowed_host(raw_entry)
            except ValueError:
                raise invalid("外部复核allowlist配置无效") from None
            if host == allowed_host and (allowed_port is None or allowed_port == port):
                return True
        return False

    @staticmethod
    def _parse_allowed_host(entry: Any) -> tuple[str, int | None]:
        if not isinstance(entry, str):
            raise ValueError("invalid host")
        value = entry.strip().lower()
        if not value or "*" in value or "://" in value or any(
            character in value for character in "/?#@"
        ):
            raise ValueError("invalid host")
        try:
            ipaddress.ip_address(value)
            return value, None
        except ValueError:
            pass
        parsed = urlsplit("//" + value)
        if not parsed.hostname or parsed.path or parsed.username is not None:
            raise ValueError("invalid host")
        host = parsed.hostname.lower()
        if "*" in host:
            raise ValueError("invalid host")
        return host, parsed.port

    @staticmethod
    def _loopback(host: str) -> bool:
        if host == "localhost":
            return True
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False


def review_adapter_from_settings(settings: Any) -> LocalReviewAdapter | HttpReviewAdapter:
    if getattr(settings, "http_review_enabled", False):
        return HttpReviewAdapter(settings=settings)
    return LocalReviewAdapter()


__all__ = [
    "RetryGuard",
    "LocalReviewAdapter",
    "HttpReviewAdapter",
    "review_adapter_from_settings",
]