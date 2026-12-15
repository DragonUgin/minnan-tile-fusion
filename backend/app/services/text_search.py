"""文字检索服务：加载静态属性表并调用算法层，不做概率或准确率断言。"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.algorithms import text_search as attribute_search

DATA_DIR = Path(__file__).resolve().parents[1] / "data"
THUMB_BASE = "/api/v1/patterns"


@lru_cache(maxsize=1)
def _load_bundle() -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    table: dict[str, dict[str, Any]] = {}
    extra: dict[str, dict[str, Any]] = {}
    table_path = DATA_DIR / "pattern_attributes.json"
    if table_path.is_file():
        payload = json.loads(table_path.read_text(encoding="utf-8"))
        table = dict(payload.get("patterns") or {})
    extra_path = DATA_DIR / "attributes_extra.json"
    if extra_path.is_file():
        extra = dict(json.loads(extra_path.read_text(encoding="utf-8")))
    return table, extra


def search_text(query: str, top_k: int = 8) -> dict[str, Any]:
    table, extra = _load_bundle()
    return attribute_search.search(query, table, extra, top_k=top_k, thumb_base=THUMB_BASE)

def attributes_of(code: str) -> dict[str, Any]:
    """按 pattern code 读取静态属性（配色与色卡），供识别候选展示使用。"""
    table, _ = _load_bundle()
    return dict(table.get(code) or {})