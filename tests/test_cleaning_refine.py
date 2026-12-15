"""砖缝吸附模块测试：合成图，不读取真实素材。"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import numpy as np
from app.cleaning.refine import edge_support, gradient_maps, snap_quad_grad
from PIL import Image, ImageDraw


def _scene(size: int = 1400, margin: int = 200, line: int = 6) -> Image.Image:
    image = Image.new("RGB", (size, size), (245, 245, 240))
    draw = ImageDraw.Draw(image)
    draw.rectangle(
        [margin, margin, size - margin, size - margin],
        outline=(15, 15, 15),
        width=line,
    )
    return image


def _gray(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L"), dtype=np.float32) / 255.0


def _quad(size: int = 1400, margin: int = 200) -> np.ndarray:
    return np.array(
        [
            [margin, margin],
            [size - margin, margin],
            [size - margin, size - margin],
            [margin, size - margin],
        ],
        dtype=np.float64,
    )


def _perturb(quad: np.ndarray) -> np.ndarray:
    return np.array(
        [
            [quad[0][0] - 5, quad[0][1] + 4],
            [quad[1][0] + 5, quad[1][1] - 4],
            [quad[2][0] + 4, quad[2][1] + 5],
            [quad[3][0] - 4, quad[3][1] - 5],
        ],
        dtype=np.float64,
    )


def test_snap_quad_recovers_offset_quad():
    image = _scene()
    gray = _gray(image)
    gx, gy = gradient_maps(gray)
    truth = _quad()
    coarse = _perturb(truth)
    result = snap_quad_grad(gx, gy, coarse, radius=20, angle_deg=2.0, stations=140)
    snapped = np.asarray(result["quad"], dtype=np.float64)
    errors = np.linalg.norm(snapped - truth, axis=1)
    assert errors.max() <= 3.0, errors.tolist()
    assert len(result["edges"]) == 4


def test_snap_quad_blank_image_does_not_crash():
    image = Image.new("RGB", (800, 800), (250, 250, 250))
    gray = _gray(image)
    gx, gy = gradient_maps(gray)
    result = snap_quad_grad(gx, gy, _quad(800, 100), radius=10)
    assert np.asarray(result["quad"]).shape == (4, 2)
    assert np.all(np.isfinite(np.asarray(result["quad"], dtype=np.float64)))


def test_edge_support_high_on_edge_low_off_edge():
    image = _scene()
    gray = _gray(image)
    gx, gy = gradient_maps(gray)
    truth = _quad()
    on = edge_support(gx, gy, truth[0], truth[1], inward=(0, 1))
    off = edge_support(gx, gy, truth[0] + [0, 20], truth[1] + [0, 20], inward=(0, 1))
    assert on["support"] >= 0.8, on
    assert off["support"] <= 0.2, off


def test_matches_cleaning_service_seams():
    seams_path = Path(__file__).resolve().parents[1] / "cleaning-service" / "src" / "seams.py"
    if not seams_path.is_file():
        return
    spec = importlib.util.spec_from_file_location("cleaning_service_seams", seams_path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    image = _scene()
    gray = _gray(image)
    gx, gy = gradient_maps(gray)
    coarse = _perturb(_quad())
    ours = snap_quad_grad(gx, gy, coarse, radius=30, angle_deg=2.0, stations=140)
    theirs = module.snap_quad_grad(gx, gy, coarse, radius=30, angle_deg=2.0, stations=140)
    diff = np.abs(np.asarray(ours["quad"]) - np.asarray(theirs["quad"])).max()
    assert diff <= 1e-6, diff