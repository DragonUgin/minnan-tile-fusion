"""客户端元数据与文字说明的解析、校验与规范化。"""

import json
import math
from typing import Any

from app.core.errors import AppError, bad_request
from app.storage.formats import canonical_json_bytes

from .constants import _METADATA_MAX_BYTES, _METADATA_MAX_DEPTH


def _normalize_description(raw: str | None) -> str | None:
    """规范化任务文字说明，去除首尾空白并限制长度。"""
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    if len(text) > 2000:
        raise bad_request("VALIDATION_ERROR", "文字说明不能超过2000字符")
    return text


def parse_client_metadata(raw: str | None) -> dict[str, Any] | None:
    """解析客户端元数据，要求严格 JSON 并完成规范化。"""
    if raw is None:
        return None
    try:
        encoded = raw.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise bad_request("VALIDATION_ERROR", "client_metadata必须是有效UTF-8 JSON") from exc
    if len(encoded) > _METADATA_MAX_BYTES:
        raise bad_request("VALIDATION_ERROR", "client_metadata超过16KiB限制")

    def reject_constant(value: str) -> None:
        raise ValueError(f"non-finite number: {value}")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate key: {key}")
            result[key] = value
        return result

    try:
        value = json.loads(
            raw,
            parse_constant=reject_constant,
            object_pairs_hook=unique_object,
        )
        _validate_metadata_value(value, 0)
        canonical_json_bytes(value)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError, TypeError, RecursionError) as exc:
        if isinstance(exc, AppError):
            raise
        raise bad_request("VALIDATION_ERROR", "client_metadata不是严格有效的JSON") from exc
    if not isinstance(value, dict):
        raise bad_request("VALIDATION_ERROR", "client_metadata必须是JSON object")
    normalized = canonical_json_bytes(value).decode("utf-8")
    return json.loads(normalized)


def _validate_metadata_value(value: Any, depth: int) -> None:
    """递归校验元数据嵌套深度与数值有限性。"""
    if depth > _METADATA_MAX_DEPTH:
        raise ValueError("metadata nesting too deep")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("metadata number must be finite")
    if isinstance(value, dict):
        for item in value.values():
            _validate_metadata_value(item, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _validate_metadata_value(item, depth + 1)