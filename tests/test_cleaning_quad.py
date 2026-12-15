"""内置清洗几何模块的单元测试：合成图，不读取真实花砖库。"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.cleaning import CleaningError, clean_tile, clean_tile_normalized, normalize_quad
from app.cleaning import quad as quad_module


def _png(image: Image.Image, **save_kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", **save_kwargs)
    return buffer.getvalue()


def _tile_scene(size: int = 1600, inner: int = 1400) -> Image.Image:
    """白底 + 中央彩色棋盘，四角正好落在彩色区域边界上。"""
    image = Image.new("RGB", (size, size), (255, 255, 255))
    draw = ImageDraw.Draw(image)
    start = (size - inner) // 2
    end = start + inner
    step = inner // 8
    for row in range(8):
        for col in range(8):
            if (row + col) % 2 == 0:
                continue
            x0 = start + col * step
            y0 = start + row * step
            draw.rectangle([x0, y0, x0 + step - 1, y0 + step - 1], fill=(40, 60, 150))
    draw.rectangle([start, start, end, end], outline=(20, 20, 20), width=6)
    return image


def _inner_quad(size: int = 1600, inner: int = 1400):
    start = (size - inner) / 2
    end = start + inner
    return [[start, start], [end, start], [end, end], [start, end]]


def test_square_quad_returns_square():
    result = clean_tile(_png(_tile_scene()), _inner_quad(), size=1024)
    assert result.mode == "A"
    assert result.width == result.height
    assert result.rgb.shape == (result.height, result.width, 3)
    assert float(result.rgb.mean()) > 10
    assert result.notes


def test_no_upscale_keeps_native_long_side():
    result = clean_tile(_png(_tile_scene(size=900, inner=700)), _inner_quad(size=900, inner=700))
    assert max(result.width, result.height) <= 1024
    assert any("未做插值放大" in note for note in result.notes)


def test_perspective_quad_rectifies_to_square():
    image = _tile_scene(1600, 1400)
    quad = [[120, 90], [1460, 130], [1430, 1470], [90, 1430]]
    result = clean_tile(_png(image), quad, size=1024)
    assert result.mode == "A"
    assert result.width == result.height
    assert float(result.rgb.mean()) > 10


def test_strip_mode_b_keeps_long_ratio():
    image = Image.new("RGB", (1800, 900), (200, 120, 60))
    ImageDraw.Draw(image).rectangle([100, 100, 1700, 800], outline=(0, 0, 0), width=8)
    quad = [[100, 100], [1700, 100], [1700, 800], [100, 800]]
    result = clean_tile(_png(image), quad, size=1024, mode="B", ratio=2.0)
    assert result.mode == "B"
    assert result.width > result.height
    assert result.width == 1024


def test_shuffled_quad_is_reordered():
    ordered = normalize_quad([[100, 100], [1500, 100], [1500, 1500], [100, 1500]])
    shuffled = normalize_quad([[1500, 1500], [100, 1500], [100, 100], [1500, 100]])
    assert ordered == shuffled

    image = _tile_scene()
    left = clean_tile(_png(image), ordered, size=1024)
    right = clean_tile(_png(image), [[1500, 1500], [100, 1500], [100, 100], [1500, 100]], size=1024)
    assert left.rgb.shape == right.rgb.shape
    assert abs(float(left.rgb.mean()) - float(right.rgb.mean())) < 1.0


def test_invalid_quad_raises_cleaning_error():
    payload = _png(_tile_scene())
    with pytest.raises(CleaningError):
        clean_tile(payload, [[0, 0], [10, 0], [10, 10]])
    with pytest.raises(CleaningError):
        clean_tile(payload, [[0, 0], [500, 0], [1000, 0], [1500, 0]])


def test_exif_orientation_is_applied():
    image = Image.new("RGB", (1200, 600), (90, 90, 90))
    exif = Image.Exif()
    exif[274] = 6
    payload = _png(image, exif=exif.tobytes())
    decoded = quad_module._decode(payload)
    assert decoded.size == (600, 1200)


def test_normalized_quad_and_out_of_range():
    payload = _png(_tile_scene())
    result = clean_tile_normalized(
        payload,
        [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]],
        size=1024,
    )
    assert result.width == result.height
    with pytest.raises(CleaningError):
        clean_tile_normalized(payload, [[0.0, 0.0], [1.2, 0.0], [1.0, 1.0], [0.0, 1.0]])


def test_frame_touching_quad_reports_missing_sides():
    payload = _png(_tile_scene())
    result = clean_tile(payload, [[0, 0], [1600, 0], [1600, 1600], [0, 1600]], size=1024)
    assert result.missing_sides == ["bottom", "left", "right", "top"]
    assert result.framing_complete is False
    assert result.needs_review is True


def test_all_black_image_does_not_crash():
    black = Image.new("RGB", (900, 900), (0, 0, 0))
    result = clean_tile(_png(black), [[50, 50], [850, 50], [850, 850], [50, 850]], size=1024)
    assert result.rgb.shape[0] == result.height
    assert isinstance(result.border_residue_mean, float)


def test_empty_payload_raises():
    with pytest.raises(CleaningError):
        clean_tile(b"", [[0, 0], [1, 0], [1, 1], [0, 1]])

def test_refine_records_result_and_attempts():
    payload = _png(_tile_scene())
    truth = _inner_quad()
    shifted = [[x + 6, y + 5] for x, y in truth]
    plain = clean_tile(payload, shifted, size=1024, refine=False)
    refined = clean_tile(payload, shifted, size=1024, refine=True, refine_radius=20)
    assert plain.refine is None
    assert refined.refine is not None
    assert refined.refine["coarse"] != refined.refine["refined"]
    assert len(refined.attempts) == 5
    assert all("tier" in item and "residue" in item for item in refined.attempts)

    def error(points):
        return max(
            ((points[i][0] - truth[i][0]) ** 2 + (points[i][1] - truth[i][1]) ** 2) ** 0.5
            for i in range(4)
        )

    assert error(refined.refine["refined"]) <= error(refined.refine["coarse"]) + 1.0