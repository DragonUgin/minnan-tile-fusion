"""VLM 定位适配器测试：全部使用 mock，不发起真实网络请求。"""

from __future__ import annotations

import io

import app.cleaning.locate as locate_module
import pytest
from app.cleaning.locate import CleaningNeedsVlm, VlmConfig, locate_quad
from PIL import Image, ImageDraw


def _scene(size: int = 800) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 235))
    ImageDraw.Draw(image).rectangle([100, 100, size - 100, size - 100], outline=(20, 20, 20), width=5)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _config() -> VlmConfig:
    return VlmConfig(base="http://mock.local/v1", api_key="test-key", model="mock-model", samples=1)


def test_unconfigured_vlm_raises(monkeypatch):
    for name in ("APP_CLEAN_VLM_BASE", "APP_CLEAN_VLM_API_KEY", "APP_CLEAN_VLM_MODEL", "HZ_VLM_BASE", "HZ_VLM_API_KEY", "HZ_VLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(CleaningNeedsVlm):
        locate_quad(_scene(), config=VlmConfig(base="", api_key="", model=""))


def test_locate_parses_normalized_quad(monkeypatch):
    def fake_call(guide, config, prompt):
        return '{"quad":[[0.1,0.1],[0.9,0.1],[0.9,0.9],[0.1,0.9]],"complete":true,"confidence":0.8,"note":"ok"}'

    monkeypatch.setattr(locate_module, "_call_vlm", fake_call)
    result = locate_quad(_scene(), config=_config(), samples=1)
    assert result["method"] == "vlm_locate+cv_snap"
    assert result["candidates"]
    assert result["quad"][0][0] == pytest.approx(80.0, abs=1.0)
    assert result["quad"][0][1] == pytest.approx(80.0, abs=1.0)
    assert result["snapped_quad"]


def test_locate_invalid_reply_raises(monkeypatch):
    monkeypatch.setattr(locate_module, "_call_vlm", lambda guide, config, prompt: "not json")
    with pytest.raises(CleaningNeedsVlm):
        locate_quad(_scene(), config=_config(), samples=1)