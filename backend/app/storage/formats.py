import csv
import hashlib
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Iterable
from pathlib import PurePosixPath
from typing import Any

from app.core.errors import bad_request


def canonical_json_bytes(value: Any) -> bytes:
    try:
        return json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise bad_request("VALIDATION_ERROR", "JSON包含不可序列化值或非有限数值") from exc


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def parse_json_bytes(data: bytes, max_depth: int = 20) -> Any:
    try:
        value = json.loads(data.decode("utf-8-sig"), parse_constant=_reject_constant)
        _check_depth(value, max_depth)
        return value
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise bad_request("VALIDATION_ERROR", "JSON格式无效") from exc


def read_csv_bytes(data: bytes) -> list[dict[str, str]]:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise bad_request("IMPORT_MAPPING_INVALID", "CSV必须使用UTF-8编码") from exc
    try:
        reader = csv.DictReader(io.StringIO(text, newline=""), dialect="excel", strict=True)
        if not reader.fieldnames or any(field is None or not field.strip() for field in reader.fieldnames):
            raise bad_request("IMPORT_MAPPING_INVALID", "CSV表头无效")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise bad_request("IMPORT_MAPPING_INVALID", "CSV表头存在重复字段")
        rows: list[dict[str, str]] = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise bad_request("IMPORT_MAPPING_INVALID", "CSV列数不一致")
            rows.append({key: value.strip() for key, value in row.items()})
        return rows
    except csv.Error as exc:
        raise bad_request("IMPORT_MAPPING_INVALID", "CSV格式无效") from exc


def safe_csv_cell(value: Any) -> str:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    text = "" if value is None else str(value)
    index = 0
    while index < len(text) and (
        text[index].isspace() or unicodedata.category(text[index]) == "Cc"
    ):
        index += 1
    leading = text[:index]
    first = text[index : index + 1]
    if first in {"=", "+", "-", "@"} or "\t" in leading or "\r" in leading:
        return "'" + text
    return text


def safe_zip_entry_name(value: str) -> str:
    if not value or "\x00" in value or "\\" in value:
        raise bad_request("VALIDATION_ERROR", "ZIP条目名无效")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {"", ".", ".."} for part in path.parts):
        raise bad_request("VALIDATION_ERROR", "ZIP条目名包含非法路径")
    if ":" in path.parts[0] or not re.fullmatch(r"[\w./@+-]{1,256}", value, re.UNICODE):
        raise bad_request("VALIDATION_ERROR", "ZIP条目名包含非法字符")
    return value


def write_safe_zip(entries: Iterable[tuple[str, bytes]]) -> bytes:
    output = io.BytesIO()
    seen: set[str] = set()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            safe_name = safe_zip_entry_name(name)
            if safe_name in seen:
                raise bad_request("VALIDATION_ERROR", "ZIP条目名重复")
            seen.add(safe_name)
            archive.writestr(safe_name, content)
    return output.getvalue()


def _reject_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def _check_depth(value: Any, max_depth: int, current: int = 0) -> None:
    if current > max_depth:
        raise bad_request("VALIDATION_ERROR", "JSON嵌套深度超过限制")
    if isinstance(value, dict):
        for item in value.values():
            _check_depth(item, max_depth, current + 1)
    elif isinstance(value, list):
        for item in value:
            _check_depth(item, max_depth, current + 1)