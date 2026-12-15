"""清洗辅助阶段测试：prepare / propose / zoom，合成图。"""

from __future__ import annotations

import io

from app.cleaning.stages import prepare, propose, zoom
from PIL import Image, ImageDraw


def _scene(size: int = 1600) -> Image.Image:
    image = Image.new("RGB", (size, size), (245, 244, 238))
    draw = ImageDraw.Draw(image)
    draw.rectangle([180, 180, size - 180, size - 180], outline=(20, 20, 20), width=6)
    for position in range(380, size - 180, 200):
        draw.line([(position, 180), (position, size - 180)], fill=(120, 120, 120), width=3)
        draw.line([(180, position), (size - 180, position)], fill=(120, 120, 120), width=3)
    return image


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_prepare_returns_reference_images():
    result = prepare(_png(_scene()))
    assert result.width == 1600
    assert result.height == 1600
    for payload in (result.image_png, result.ruler_png, result.grid_png, result.grid_fine_png):
        assert payload
        decoded = Image.open(io.BytesIO(payload))
        decoded.load()
        assert max(decoded.size) <= 1600


def test_propose_returns_candidates_in_tl_tr_br_bl_order():
    result = propose(_png(_scene()))
    assert result["candidates"], result
    first = result["candidates"][0]
    quad = first["quad"]
    assert len(quad) == 4
    # 候选必须是 TL, TR, BR, BL 的顺时针矩形
    assert quad[0][0] <= quad[1][0]
    assert quad[0][1] <= quad[3][1]
    assert quad[1][1] <= quad[2][1]
    assert quad[2][0] >= quad[3][0]
    assert first["edge_support_mean"] >= 0.0
    assert result["preview_png"]


def test_zoom_returns_bounded_image():
    payload = zoom(_png(_scene()), [300, 300, 900, 900], scale=2.0, step=40, max_side=600)
    image = Image.open(io.BytesIO(payload))
    image.load()
    assert max(image.size) <= 600