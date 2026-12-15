"""清洗编排服务测试：manual/auto 路径与异常透传。"""

from __future__ import annotations

import io

import pytest
from app.cleaning.locate import CleaningNeedsVlm
from app.cleaning.quad import CleaningError
from app.services.cleaning import CleaningService
from PIL import Image, ImageDraw


def _scene(size: int = 800) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 235))
    ImageDraw.Draw(image).rectangle([100, 100, size - 100, size - 100], outline=(20, 20, 20), width=5)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _quad() -> list[list[float]]:
    return [[0.125, 0.125], [0.875, 0.125], [0.875, 0.875], [0.125, 0.875]]


def test_manual_clean_returns_upload():
    service = CleaningService()
    result = service.clean_bytes(_scene(), _quad(), clean_mode="manual", refine=False)
    assert result.png
    assert result.summary["method"].startswith("v2_")
    assert result.operation["applied_by"] == "cleaning.v2"


def test_manual_clean_without_quad_raises():
    service = CleaningService()
    with pytest.raises(CleaningError):
        service.clean_bytes(_scene(), clean_mode="manual")


def test_auto_clean_requires_vlm(monkeypatch):
    import app.cleaning.locate as locate_module

    def fail(*args, **kwargs):
        raise CleaningNeedsVlm("needs_vlm: no key")

    monkeypatch.setattr(locate_module, "locate_quad", fail)
    service = CleaningService()
    with pytest.raises(CleaningNeedsVlm):
        service.clean_bytes(_scene(), clean_mode="auto")