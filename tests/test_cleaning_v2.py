from __future__ import annotations

import io

from app.cleaning.v2 import clean_upload_v2, compare_cleaning
from PIL import Image, ImageDraw


def _scene(size: int = 300) -> bytes:
    image = Image.new("RGB", (size, size), (240, 240, 235))
    ImageDraw.Draw(image).rectangle([40, 40, size - 40, size - 40], outline=(20, 20, 20), width=5)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _quad() -> list[list[float]]:
    return [[0.15, 0.15], [0.85, 0.15], [0.85, 0.85], [0.15, 0.85]]


def test_clean_v2_manual_has_single_snap_trace():
    result = clean_upload_v2(
        _scene(),
        _quad(),
        clean_mode="manual",
        want_preview=False,
        want_edges=False,
    )
    assert result.method.startswith("v2_")
    assert result.summary["method"].startswith("v2_")
    assert result.operation["applied_by"] == "cleaning.v2"
    assert result.refine is not None
    assert result.trace is not None
    assert result.trace["schema_version"] == "clean.trace.v1"
    assert result.trace["stages"]["warp"]["final_shape_pred"] in {"square", "long"}
    assert result.trace["stages"]["cv_snap"]["source_quad"]


def test_compare_cleaning_returns_legacy_and_v2():
    comparison = compare_cleaning(_scene(), _quad(), clean_mode="manual")
    assert "legacy" in comparison
    assert "v2" in comparison
    assert comparison["legacy"]["method"] == "manual_quad"
    assert comparison["v2"]["method"].startswith("v2_")