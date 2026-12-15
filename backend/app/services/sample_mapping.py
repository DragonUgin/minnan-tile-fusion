import json
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.core.errors import bad_request
from app.schemas.samples import MappingEntry
from app.storage.formats import parse_json_bytes, read_csv_bytes


@dataclass(frozen=True)
class MappingRow:
    row_number: int
    entry: MappingEntry | None
    relative_path: str | None
    error: str | None = None


class SampleMappingParser:
    def parse(self, data: bytes, mapping_format: str) -> list[MappingRow]:
        if mapping_format == "json":
            return self._parse_json(data)
        if mapping_format == "csv":
            return self._parse_csv(data)
        raise bad_request("IMPORT_MAPPING_INVALID", "映射格式仅支持csv或json")

    @staticmethod
    def _parse_json(data: bytes) -> list[MappingRow]:
        document = parse_json_bytes(data)
        if not isinstance(document, dict) or set(document) != {"schema_version", "items"}:
            raise bad_request("IMPORT_MAPPING_INVALID", "JSON映射必须为sample-mapping.v1对象")
        if document.get("schema_version") != "sample-mapping.v1" or not isinstance(document.get("items"), list):
            raise bad_request("IMPORT_MAPPING_INVALID", "JSON映射schema_version或items无效")
        if len(document["items"]) > 10_000:
            raise bad_request("IMPORT_MAPPING_INVALID", "映射条目数量超过限制")
        return [_json_row(item, index) for index, item in enumerate(document["items"], start=1)]

    @staticmethod
    def _parse_csv(data: bytes) -> list[MappingRow]:
        raw_rows = read_csv_bytes(data)
        if len(raw_rows) > 10_000:
            raise bad_request("IMPORT_MAPPING_INVALID", "映射条目数量超过限制")
        allowed = set(MappingEntry.model_fields)
        rows: list[MappingRow] = []
        for index, raw in enumerate(raw_rows, start=2):
            if set(raw) - allowed:
                rows.append(MappingRow(index, None, raw.get("relative_path") or None, "CSV包含未知字段"))
                continue
            try:
                converted = _convert_csv_row(raw)
                rows.append(_entry_row(converted, index))
            except (ValueError, TypeError, json.JSONDecodeError):
                rows.append(MappingRow(index, None, raw.get("relative_path") or None, "CSV扩展JSON字段无效"))
        return rows


def _json_row(item: Any, index: int) -> MappingRow:
    if not isinstance(item, dict):
        return MappingRow(index, None, None, "映射条目必须为对象")
    relative_path = item.get("relative_path") if isinstance(item.get("relative_path"), str) else None
    try:
        return MappingRow(index, MappingEntry.model_validate(item), relative_path)
    except ValidationError:
        return MappingRow(index, None, relative_path, "映射行字段或类型无效")


def _entry_row(item: dict[str, Any], index: int) -> MappingRow:
    try:
        return MappingRow(index, MappingEntry.model_validate(item), item.get("relative_path"))
    except ValidationError:
        return MappingRow(index, None, item.get("relative_path"), "映射行字段或类型无效")


def _convert_csv_row(raw: dict[str, str]) -> dict[str, Any]:
    converted: dict[str, Any] = {
        key: (value if value != "" else None) for key, value in raw.items()
    }
    for field in ("labels", "metadata"):
        value = raw.get(field, "")
        converted[field] = json.loads(value) if value else ([] if field == "labels" else {})
    aliases = raw.get("aliases", "")
    if aliases.startswith("["):
        converted["aliases"] = json.loads(aliases)
    else:
        converted["aliases"] = [item.strip() for item in aliases.split("|") if item.strip()]
    if converted.get("pattern_code") is None and not converted["labels"]:
        converted["pattern_code"] = None
    return converted