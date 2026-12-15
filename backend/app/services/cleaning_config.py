"""清洗层 VLM provider 配置：本地加密存储 + 运行时读取。

API Key 使用 Windows DPAPI 加密（绑定当前 Windows 用户）；非 Windows 环境
仅保存 base64 占位，便于开发测试，生产请改用 KMS。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import Settings
from app.core.errors import bad_request

CONFIG_NAME = "cleaning_provider.json"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes):
    buffer = ctypes.create_string_buffer(data)
    return _DataBlob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char))), buffer


def _protect(data: bytes) -> str:
    if sys.platform != "win32":
        return "plain:" + base64.b64encode(data).decode("ascii")
    source, keepalive = _blob(data)
    protected = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    if not crypt32.CryptProtectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(protected)
    ):
        raise OSError("CryptProtectData failed")
    try:
        raw = ctypes.string_at(protected.pbData, protected.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(protected.pbData)
    return "dpapi:" + base64.b64encode(raw).decode("ascii")


def _unprotect(token: str) -> str:
    if token.startswith("plain:"):
        return base64.b64decode(token[6:]).decode("utf-8")
    if not token.startswith("dpapi:"):
        raise ValueError("unknown protection")
    raw = base64.b64decode(token[6:])
    if sys.platform != "win32":
        raise ValueError("DPAPI is unavailable")
    source, keepalive = _blob(raw)
    clear = _DataBlob()
    crypt32 = ctypes.windll.crypt32
    if not crypt32.CryptUnprotectData(
        ctypes.byref(source), None, None, None, None, 0, ctypes.byref(clear)
    ):
        raise OSError("CryptUnprotectData failed")
    try:
        data = ctypes.string_at(clear.pbData, clear.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(clear.pbData)
    return data.decode("utf-8")


def _config_path(settings: Settings) -> Path:
    return Path(settings.storage_root) / "config" / CONFIG_NAME


def _validate_base_url(value: str) -> str:
    value = value.strip()
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise bad_request("VALIDATION_ERROR", "Base URL 必须是 http(s) 完整地址")
    if parsed.username or parsed.password:
        raise bad_request("VALIDATION_ERROR", "Base URL 不能包含用户名或密码")
    return value.rstrip("/")


def load_provider(settings: Settings) -> dict[str, Any]:
    path = _config_path(settings)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        token = raw.get("api_key_protected") or ""
        api_key = _unprotect(token) if token else ""
        return {
            "base_url": str(raw.get("base_url") or ""),
            "model": str(raw.get("model") or ""),
            "api_key": api_key,
            "thinking_enabled": bool(raw.get("thinking_enabled", False)),
            "key_last4": str(raw.get("key_last4") or ""),
            "updated_at": str(raw.get("updated_at") or ""),
        }
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def public_provider(settings: Settings) -> dict[str, Any]:
    saved = load_provider(settings)
    return {
        "configured": bool(saved.get("base_url") and saved.get("model") and saved.get("api_key")),
        "base_url": saved.get("base_url", ""),
        "model": saved.get("model", ""),
        "thinking_enabled": bool(saved.get("thinking_enabled", False)),
        "key_last4": saved.get("key_last4", ""),
        "updated_at": saved.get("updated_at", ""),
    }


def _write_provider(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        os.chmod(temporary, 0o600)
    except OSError:
        pass
    os.replace(temporary, path)


def update_api_key(settings: Settings, api_key: str) -> dict[str, Any]:
    """只改密钥，接口地址与模型保持不变。"""
    key = (api_key or "").strip()
    if not key:
        raise bad_request("VALIDATION_ERROR", "API Key 不能为空")
    existing = load_provider(settings)
    if not existing.get("base_url") or not existing.get("model"):
        raise bad_request("VALIDATION_ERROR", "请先保存接口地址与模型名")
    _write_provider(
        _config_path(settings),
        {
            "base_url": existing["base_url"],
            "model": existing["model"],
            "thinking_enabled": bool(existing.get("thinking_enabled", False)),
            "api_key_protected": _protect(key.encode("utf-8")),
            "key_last4": key[-4:],
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )
    return public_provider(settings)


def clear_api_key(settings: Settings) -> dict[str, Any]:
    """删除密钥：接口地址与模型保留，密钥清空（未配置状态）。"""
    existing = load_provider(settings)
    if not existing.get("api_key"):
        return public_provider(settings)
    _write_provider(
        _config_path(settings),
        {
            "base_url": existing.get("base_url", ""),
            "model": existing.get("model", ""),
            "thinking_enabled": bool(existing.get("thinking_enabled", False)),
            "api_key_protected": "",
            "key_last4": "",
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )
    return public_provider(settings)


def save_provider(
    settings: Settings,
    base_url: str,
    model: str,
    api_key: str | None,
    thinking_enabled: bool,
) -> dict[str, Any]:
    base_url = _validate_base_url(base_url)
    model = model.strip()
    if not model:
        raise bad_request("VALIDATION_ERROR", "模型名称不能为空")
    existing = load_provider(settings)
    key = (api_key or "").strip()
    if not key:
        key = existing.get("api_key", "")
    if not key:
        raise bad_request("VALIDATION_ERROR", "API Key 不能为空")
    _write_provider(
        _config_path(settings),
        {
            "base_url": base_url,
            "model": model,
            "thinking_enabled": bool(thinking_enabled),
            "api_key_protected": _protect(key.encode("utf-8")),
            "key_last4": key[-4:],
            "updated_at": datetime.now(UTC).isoformat(),
        },
    )
    return public_provider(settings)


def test_provider(
    settings: Settings, base_url: str, model: str, api_key: str | None, thinking_enabled: bool
) -> dict[str, Any]:
    base_url = _validate_base_url(base_url)
    model = model.strip()
    if not model:
        raise bad_request("VALIDATION_ERROR", "模型名称不能为空")
    key = (api_key or "").strip() or load_provider(settings).get("api_key", "")
    if not key:
        raise bad_request("VALIDATION_ERROR", "API Key 不能为空")
    client = httpx.Client(timeout=30.0, trust_env=False)
    try:
        response = client.get(
            base_url + "/models", headers={"Authorization": "Bearer " + key}
        )
        if response.status_code == 200:
            return {"ok": True, "status": 200, "message": "连接成功"}
        payload = {
            "model": model,
            "temperature": 0,
            "max_tokens": 8,
            "messages": [{"role": "user", "content": "回复 ok"}],
        }
        if not thinking_enabled:
            payload["reasoning_effort"] = "none"
        response = client.post(
            base_url + "/chat/completions",
            headers={"Authorization": "Bearer " + key},
            json=payload,
        )
        if response.status_code == 200:
            return {"ok": True, "status": 200, "message": "连接成功"}
        return {
            "ok": False,
            "status": response.status_code,
            "message": response.text[:300],
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": 0, "message": f"{type(exc).__name__}: {exc}"[:300]}
    finally:
        client.close()