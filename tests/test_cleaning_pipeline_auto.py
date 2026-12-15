"""auto 清洗链路测试：mock VLM 定位，不发起真实网络请求。"""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

import app.cleaning.pipeline as pipeline_module
from app.cleaning.locate import CleaningNeedsVlm
from app.cleaning.pipeline import clean_upload


def _scene(size: int = 800) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 235))
    ImageDraw.Draw(image).rectangle([100, 100, size - 100, size - 100], outline=(20, 20, 20), width=5)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _located() -> dict:
    quad = [[100.0, 100.0], [700.0, 100.0], [700.0, 700.0], [100.0, 700.0]]
    return {
        "quad": quad,
        "snapped_quad": quad,
        "select_score": 0.6,
        "select_key": 0.6,
        "aspect": 1.0,
        "edge_support": 0.7,
        "residue": 0.01,
        "missing_sides": 0,
        "confidence": 0.9,
        "complete": True,
        "note": "mock",
        "model": "mock-model",
        "method": "vlm_locate+cv_snap",
        "candidates": [{"quad": quad, "confidence": 0.9}],
    }


def test_auto_clean_uses_locate_and_records_method(monkeypatch):
    monkeypatch.setattr(pipeline_module, "locate_quad", lambda *args, **kwargs: _located(), raising=False)
    import app.cleaning.locate as locate_module

    monkeypatch.setattr(locate_module, "locate_quad", lambda *args, **kwargs: _located())
    result = clean_upload(_scene(), clean_mode="auto", want_preview=False, want_edges=False)
    assert result.method == "vlm_locate+cv_snap"
    assert result.locate is not None
    assert result.summary["method"] == "vlm_locate+cv_snap"
    assert result.summary["locate"]["confidence"] == 0.9
    assert result.operation["applied_by"] == "cleaning.v2"


def test_auto_clean_raises_needs_vlm_when_locate_fails(monkeypatch):
    import app.cleaning.locate as locate_module

    def fail(*args, **kwargs):
        raise CleaningNeedsVlm("needs_vlm: no key")

    monkeypatch.setattr(locate_module, "locate_quad", fail)
    with pytest.raises(CleaningNeedsVlm):
        clean_upload(_scene(), clean_mode="auto", want_preview=False, want_edges=False)


def test_manual_clean_requires_quad():
    from app.cleaning.quad import CleaningError

    with pytest.raises(CleaningError):
        clean_upload(_scene(), clean_mode="manual", want_preview=False, want_edges=False)