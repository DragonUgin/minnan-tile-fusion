"""文字检索：色卡、属性表打分、题材回退与检索接口。"""
from __future__ import annotations

import numpy as np
import pytest
from app.algorithms.palette import color_name, color_names_of, swatch_of_rgb
from app.algorithms.text_search import search


def _table() -> dict[str, dict]:
    return {
        "003-1": {
            "pattern_id": "p-003-1",
            "code": "003-1",
            "kuan": "003",
            "name": "闽南花砖·款003色1",
            "colors": ["绿"],
            "swatch": ["#3a7d44"],
            "sym": "pm",
            "entropy": 0.90,
            "center_edge": 1.60,
            "border": True,
            "complexity": 0.20,
        },
        "004-1": {
            "pattern_id": "p-004-1",
            "code": "004-1",
            "kuan": "004",
            "name": "闽南花砖·款004色1",
            "colors": ["红"],
            "swatch": ["#c0392b"],
            "sym": "p1",
            "entropy": 0.96,
            "center_edge": 1.00,
            "border": False,
            "complexity": 0.80,
        },
    }


def _extra() -> dict[str, dict]:
    return {
        "003": {"name": "绿万字回纹", "tags": ["万字", "几何", "回纹"]},
        "004": {"name": "叶", "tags": ["叶", "花卉"]},
    }


def test_color_name_basic_categories() -> None:
    assert color_name("#000000") == "黑"
    assert color_name("#ffffff") == "白"
    assert color_name("#ff0000") == "红"
    assert color_name("#3a7d44") == "绿"
    assert color_name("not-a-color") == "?"


def test_swatch_is_deterministic() -> None:
    rgb = np.zeros((30, 30, 3), dtype=np.uint8)
    rgb[:10] = (200, 30, 30)
    rgb[10:20] = (30, 200, 30)
    rgb[20:] = (30, 30, 200)
    first = swatch_of_rgb(rgb, k=3)
    second = swatch_of_rgb(rgb, k=3)
    assert first == second
    assert len(first) == 3
    assert all(item.startswith("#") and len(item) == 7 for item in first)


def test_color_names_of_deduplicates() -> None:
    assert color_names_of(["#ff0000", "#ee1111", "#00ff00"]) == ["红", "绿"]


def test_search_matches_exact_tag() -> None:
    result = search("回纹", _table(), _extra(), top_k=5)
    assert result["ok"] is True
    assert [item["code"] for item in result["results"]] == ["003-1"]
    assert result["results"][0]["score"] == pytest.approx(1.0)
    assert result["unanswerable_terms"] == []


def test_search_colors_and_layout() -> None:
    result = search("绿色对称带边框", _table(), _extra(), top_k=5)
    codes = [item["code"] for item in result["results"]]
    assert codes[0] == "003-1"
    assert "配色含绿" in result["results"][0]["reason"]


def test_search_unanswerable_motif_falls_back() -> None:
    result = search("玫瑰", _table(), _extra(), top_k=5)
    assert result["fallback"] is True
    assert result["unanswerable_terms"] == ["玫瑰"]
    assert result["results"], "题材未标注时应给近似候选而不是空"
    assert "只保证像" in result["note"]


def test_search_without_match_returns_empty() -> None:
    result = search("完全无关的词", _table(), _extra(), top_k=5)
    assert result["ok"] is True
    assert result["results"] == []
    assert result["n_matched"] == 0


def test_search_empty_table_is_explicit() -> None:
    result = search("回纹", {}, {}, top_k=5)
    assert result["ok"] is False
    assert "attribute table not built" in result["error"]


def test_search_thumb_url_uses_pattern_id() -> None:
    result = search("回纹", _table(), _extra(), top_k=5)
    assert result["results"][0]["thumb_url"] == "/api/v1/patterns/p-003-1/reference-image"


def test_search_endpoint_requires_login(api) -> None:
    saved = dict(api.http.cookies)
    api.http.cookies.clear()
    try:
        response = api.http.post("/api/v1/search/text", json={"query": "回纹"})
    finally:
        api.http.cookies.update(saved)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "AUTH_REQUIRED"


def test_search_endpoint_returns_payload(api) -> None:
    response = api.post("user", "/api/v1/search/text", json={"query": "回纹", "top_k": 3})
    assert response.status_code == 200
    payload = response.json()["data"]
    assert payload["ok"] is True
    assert payload["query"] == "回纹"
    assert isinstance(payload["results"], list)
    assert "coverage" in payload


def test_search_endpoint_validates_top_k(api) -> None:
    response = api.post("user", "/api/v1/search/text", json={"query": "回纹", "top_k": 0})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

def test_attributes_of_reads_library_table() -> None:
    from app.services.text_search import attributes_of

    attrs = attributes_of("008-1")
    assert attrs["code"] == "008-1"
    assert attrs.get("colors")
    assert attrs.get("swatch")
    assert attributes_of("NO-SUCH-CODE") == {}

def test_candidate_serialization_exposes_library_colors() -> None:
    from app.models import Candidate, Pattern
    from app.services.tasks.serializers import _candidate_dict

    pattern = Pattern(id="pid-008-1", code="008-1", name="演示", status="active")
    candidate = Candidate(
        id="cid-1",
        attempt_id="aid-1",
        pattern_id="pid-008-1",
        rank=1,
        distance=1.0,
        gate_passed=True,
        evidence_json={},
    )
    data = _candidate_dict(candidate, pattern)
    assert data["colors"] == ["橙", "黑"]
    assert len(data["swatch"]) == 5