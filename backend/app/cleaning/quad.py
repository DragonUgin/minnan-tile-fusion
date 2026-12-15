"""四角透视清洗：源图字节 + 四角 → 正方形成品 + 质量指标，全程内存，不落盘。

移植自清洗层 v1.1 的 ``src/hz.py``（homography / warp_quad / border_residue）
与 ``service/server.py``（norm_quad / missing_sides / ep_clean 编排），并补上
``src/seams.py`` 的 edge_support，用于判断四角是否真的贴在砖缝上。
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageOps

__all__ = [
    "CleanResult",
    "CleaningError",
    "clean_tile",
    "clean_tile_normalized",
    "normalize_quad",
]

# 与清洗层 v1.1 保持一致的阈值
_RESIDUE_MAX = 0.025
_EDGE_SUPPORT_MIN = 0.10
_RATIO_TOLERANCE = 0.01
_INSET_GAIN = 1.2
_INSET_RESIDUE_TOL = 0.004
_MIN_LONG_SIDE = 1024


class CleaningError(ValueError):
    """四角非法、图像不可解码等清洗前置错误。"""


@dataclass(frozen=True)
class CleanResult:
    """一次清洗的结果；``rgb`` 可直接喂给识别器，无需再写盘。"""

    rgb: np.ndarray
    width: int
    height: int
    mode: str
    aspect: float
    quad: list[list[float]]
    inset: int
    border_residue_mean: float
    edge_support_mean: float
    framing_complete: bool
    missing_sides: list[str]
    needs_review: bool
    notes: list[str]
    attempts: list[dict[str, Any]] = field(default_factory=list)
    refine: dict[str, Any] | None = None


# --------------------------------------------------------------------------
# 解码
# --------------------------------------------------------------------------
def _decode(image_bytes: bytes) -> Image.Image:
    if not image_bytes:
        raise CleaningError("图像内容为空")
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image.load()
    except Exception as exc:  # noqa: BLE001 - 统一转成业务错误
        raise CleaningError("图像无法解码，请确认格式正确") from exc
    # 必须先按 EXIF 方向转正，否则手机竖拍图的四角会整体错位
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, image)
    return image.convert("RGB")


# --------------------------------------------------------------------------
# 四角规范化
# --------------------------------------------------------------------------
def _coerce_quad(quad: Sequence[Sequence[float]]) -> np.ndarray:
    try:
        points = np.asarray(quad, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise CleaningError("四角必须是 4 组 [x, y] 坐标") from exc
    if points.shape != (4, 2):
        raise CleaningError("四角必须正好是 4 个点")
    if not np.all(np.isfinite(points)):
        raise CleaningError("四角坐标必须是有限数值")
    return points


def _area(points: np.ndarray) -> float:
    x = points[:, 0]
    y = points[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2.0)


def normalize_quad(
    quad: Sequence[Sequence[float]],
    width: int | None = None,
    height: int | None = None,
) -> list[list[float]]:
    """把 4 点规范成顺时针 TL, TR, BR, BL。

    ``width``/``height`` 仅用于可选的 0..1 归一化换算；给定时若所有点都落在
    [0, 1] 区间，则按宽高放大成像素坐标。其余情况只做排序，不做缩放。
    """
    points = _coerce_quad(quad)
    if (
        width
        and height
        and float(points.min()) >= 0.0
        and float(points.max()) <= 1.0
    ):
        points = points * np.array([float(width), float(height)], dtype=np.float64)
    if _area(points) < 1e-6:
        raise CleaningError("四角退化（面积为零），请重新框选")

    center = points.mean(axis=0)
    angles = np.arctan2(points[:, 1] - center[1], points[:, 0] - center[0])
    ordered = points[np.argsort(angles)]
    start = int(np.argmin(ordered.sum(axis=1)))
    ordered = np.roll(ordered, -start, axis=0)
    return [[round(float(x), 3), round(float(y), 3)] for x, y in ordered]


# --------------------------------------------------------------------------
# 单应与重采样
# --------------------------------------------------------------------------
def _homography(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    rows = []
    for (x, y), (u, v) in zip(src, dst, strict=False):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    matrix = np.asarray(rows, dtype=np.float64)
    _, _, vt = np.linalg.svd(matrix)
    h = vt[-1].reshape(3, 3)
    return h / h[2, 2]


def _bilinear_sample(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray):
    height, width = arr.shape[:2]
    inside = (xs >= 0) & (xs <= width - 1) & (ys >= 0) & (ys <= height - 1)
    x0 = np.clip(np.floor(xs), 0, width - 1).astype(np.int64)
    y0 = np.clip(np.floor(ys), 0, height - 1).astype(np.int64)
    x1 = np.clip(x0 + 1, 0, width - 1)
    y1 = np.clip(y0 + 1, 0, height - 1)
    fx = np.clip(xs - x0, 0, 1)[:, None]
    fy = np.clip(ys - y0, 0, 1)[:, None]
    out = (
        arr[y0, x0] * (1 - fx) * (1 - fy)
        + arr[y0, x1] * fx * (1 - fy)
        + arr[y1, x0] * (1 - fx) * fy
        + arr[y1, x1] * fx * fy
    )
    return out, inside


def _warp(image: Image.Image, quad: np.ndarray, out_w: int, out_h: int, ssaa: int) -> np.ndarray:
    """把四边形映射到 out_w × out_h；ssaa>1 时先超采样再 LANCZOS 缩小抗摩尔纹。"""
    dst = np.array(
        [[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]],
        dtype=np.float64,
    )
    if ssaa > 1:
        big = _warp(image, quad, out_w * ssaa, out_h * ssaa, 1)
        small = np.asarray(
            Image.fromarray(big).resize((out_w, out_h), Image.Resampling.LANCZOS),
            dtype=np.uint8,
        )
        return small
    arr = np.asarray(image, dtype=np.float32)
    inverse = np.linalg.inv(_homography(quad, dst))
    yy, xx = np.mgrid[0:out_h, 0:out_w]
    ones = np.ones(out_w * out_h)
    mapped = np.stack([xx.ravel(), yy.ravel(), ones], axis=1) @ inverse.T
    sx = mapped[:, 0] / mapped[:, 2]
    sy = mapped[:, 1] / mapped[:, 2]
    values, inside = _bilinear_sample(arr, sx, sy)
    out = np.zeros((out_h, out_w, 3), dtype=np.uint8)
    out.reshape(-1, 3)[inside] = np.clip(values[inside], 0, 255).astype(np.uint8)
    return out


# --------------------------------------------------------------------------
# 指标
# --------------------------------------------------------------------------
def _side_stats(quad: np.ndarray) -> dict:
    sides = np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
    top, right, bottom, left = (float(v) for v in sides)
    angles = []
    for i in range(4):
        prev = quad[(i - 1) % 4] - quad[i]
        nxt = quad[(i + 1) % 4] - quad[i]
        cosine = float(np.dot(prev, nxt) / (np.linalg.norm(prev) * np.linalg.norm(nxt) + 1e-9))
        angles.append(math.degrees(math.acos(max(-1.0, min(1.0, cosine)))))
    return {
        "width": (top + bottom) / 2.0,
        "height": (left + right) / 2.0,
    }


def _border_residue_mean(rgb: np.ndarray, band: int = 4) -> float:
    arr = rgb.astype(np.float32)
    diffs = []
    for side in ("top", "bottom", "left", "right"):
        if side == "top":
            outer, inner = arr[:band], arr[band : 2 * band]
        elif side == "bottom":
            outer, inner = arr[-band:], arr[-2 * band : -band]
        elif side == "left":
            outer, inner = arr[:, :band], arr[:, band : 2 * band]
        else:
            outer, inner = arr[:, -band:], arr[:, -2 * band : -band]
        diffs.append(
            float(np.abs(outer.mean(axis=(0, 1)) - inner.mean(axis=(0, 1))).mean() / 255.0)
        )
    return round(float(np.mean(diffs)), 4)


def _gradient_maps(gray: np.ndarray):
    gx = np.zeros_like(gray)
    gy = np.zeros_like(gray)
    gx[:, 1:-1] = (gray[:, 2:] - gray[:, :-2]) / 2.0
    gy[1:-1, :] = (gray[2:, :] - gray[:-2, :]) / 2.0
    return gx, gy


def _unit(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 1e-9 else vec


def _edge_support(gx, gy, p1, p2, inward, *, stations: int = 120, band: float = 2.5, thresh: float = 0.015) -> float:
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    length = float(np.linalg.norm(p2 - p1))
    if length < 10:
        return 0.0
    direction = _unit(p2 - p1)
    normal = _unit(np.asarray(inward, dtype=np.float64))
    ts = np.linspace(0.05, 0.95, stations) * length
    offsets = np.arange(-band, band + 0.001, 0.5)
    base = p1[None, :] + ts[:, None] * direction[None, :]
    pts = base[:, None, :] + offsets[None, :, None] * normal[None, None, :]
    height, width = gx.shape[:2]
    px = np.clip(pts[..., 0].ravel(), 0, width - 1)
    py = np.clip(pts[..., 1].ravel(), 0, height - 1)
    gx_vals = _sample_grid(gx, px, py).reshape(len(ts), len(offsets))
    gy_vals = _sample_grid(gy, px, py).reshape(len(ts), len(offsets))
    resp = np.abs(gx_vals * normal[0] + gy_vals * normal[1]).max(axis=1)
    return float((resp > thresh).mean())


def _sample_grid(field: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    height, width = field.shape[:2]
    x = np.clip(xs, 0, width - 1.001)
    y = np.clip(ys, 0, height - 1.001)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    return (
        field[y0, x0] * (1 - fx) * (1 - fy)
        + field[y0, x0 + 1] * fx * (1 - fy)
        + field[y0 + 1, x0] * (1 - fx) * fy
        + field[y0 + 1, x0 + 1] * fx * fy
    )


def _missing_sides(quad: np.ndarray, width: int, height: int, eps: float = 3.0) -> list[str]:
    sides = set()
    for x, y in quad:
        if x <= eps:
            sides.add("left")
        if x >= width - eps:
            sides.add("right")
        if y <= eps:
            sides.add("top")
        if y >= height - eps:
            sides.add("bottom")
    return sorted(sides)


# --------------------------------------------------------------------------
# 主流程
# --------------------------------------------------------------------------
def _inset_quad(quad: np.ndarray, inset_px: float) -> np.ndarray:
    if inset_px <= 0:
        return quad
    result = quad.copy()
    for i in range(4):
        prev_edge = result[i] - result[(i - 1) % 4]
        next_edge = result[(i + 1) % 4] - result[i]
        prev_normal = np.array([-prev_edge[1], prev_edge[0]], dtype=np.float64)
        next_normal = np.array([-next_edge[1], next_edge[0]], dtype=np.float64)
        prev_normal /= np.linalg.norm(prev_normal) + 1e-9
        next_normal /= np.linalg.norm(next_normal) + 1e-9
        bisector = prev_normal + next_normal
        bisector /= np.linalg.norm(bisector) + 1e-9
        result[i] = result[i] + bisector * inset_px * _INSET_GAIN
    return result


def _clean_image(
    image: Image.Image,
    quad: Sequence[Sequence[float]],
    *,
    size: int,
    mode: str,
    ratio: float,
    inset_tiers: Sequence[int],
    max_ssaa: int,
    refine: bool = False,
    refine_radius: float = 10.0,
    refine_angle_deg: float = 0.8,
) -> CleanResult:
    width, height = image.size
    raw = _coerce_quad(quad)
    ordered = np.asarray(normalize_quad(raw), dtype=np.float64)
    reordered = not np.allclose(raw, ordered, atol=1e-6)
    if _area(ordered) < 1e-6:
        raise CleaningError("四角退化（面积为零），请重新框选")

    refine_info: dict[str, Any] | None = None
    if refine:
        from .refine import gradient_maps, snap_quad_grad

        gray = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
        gx, gy = gradient_maps(gray)
        snapped = snap_quad_grad(
            gx,
            gy,
            ordered,
            radius=refine_radius,
            angle_deg=refine_angle_deg,
            stations=120,
        )
        refined = np.asarray(snapped["quad"], dtype=np.float64)
        if refined.shape == (4, 2) and _area(refined) > 1e-6:
            refine_info = {
                "coarse": [
                    [round(float(x), 2), round(float(y), 2)] for x, y in ordered
                ],
                "refined": [
                    [round(float(x), 2), round(float(y), 2)] for x, y in refined
                ],
                "edges": snapped.get("edges", []),
            }
            ordered = refined

    stats = _side_stats(ordered)
    min_side = max(1.0, min(stats["width"], stats["height"]))

    selected_mode = (mode or "auto").upper()
    if selected_mode not in ("A", "B"):
        selected_mode = "A" if 0.92 <= stats["width"] / max(stats["height"], 1e-6) <= 1.08 else "B"

    if selected_mode == "A":
        out_w = out_h = int(size)
    else:
        aspect = ratio if ratio and ratio > 0 else stats["width"] / max(stats["height"], 1e-6)
        aspect = max(0.1, min(10.0, float(aspect)))
        if aspect >= 1:
            out_w, out_h = int(size), max(1, int(round(size / aspect)))
        else:
            out_w, out_h = max(1, int(round(size * aspect))), int(size)

    native = max(stats["width"], stats["height"])
    upscaled = native < max(out_w, out_h)
    if upscaled:
        scale = native / max(out_w, out_h)
        out_w = max(1, int(round(out_w * scale)))
        out_h = max(1, int(round(out_h * scale)))

    # 档位按短边比例换算，避免 4000px 大图和 800px 小图行为完全不同
    tier_scale = min_side / 1024.0
    trials = []
    attempts: list[dict[str, Any]] = []
    best_residue = None
    for tier in inset_tiers:
        inset_px = min(float(tier) * tier_scale, min_side * 0.1)
        candidate = _inset_quad(ordered, inset_px)
        preview = _warp(image, candidate, out_w, out_h, 1)
        residue = _border_residue_mean(preview)
        trials.append((inset_px, residue))
        attempts.append(
            {
                "tier": int(tier),
                "inset_px": round(float(inset_px), 2),
                "residue": round(float(residue), 4),
            }
        )
        if best_residue is None or residue < best_residue:
            best_residue = residue
    chosen_inset, chosen_residue = trials[0]
    for inset_px, residue in trials:
        if residue <= (best_residue or 0.0) + _INSET_RESIDUE_TOL:
            chosen_inset, chosen_residue = inset_px, residue
            break

    final_quad = _inset_quad(ordered, chosen_inset)
    ssaa = 2 if min_side / max(out_w, out_h) >= 1.15 else 1
    ssaa = max(1, min(int(max_ssaa), ssaa))
    rgb = _warp(image, final_quad, out_w, out_h, ssaa)

    gray = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
    gx, gy = _gradient_maps(gray)
    supports = []
    for i in range(4):
        p1, p2 = ordered[i], ordered[(i + 1) % 4]
        direction = _unit(p2 - p1)
        inward = np.array([-direction[1], direction[0]], dtype=np.float64)
        supports.append(_edge_support(gx, gy, p1, p2, inward))
    edge_support_mean = round(float(np.mean(supports)), 4)

    missing = _missing_sides(ordered, width, height)
    aspect_out = round(out_w / max(out_h, 1), 4)
    ratio_deviation = abs(aspect_out - 1.0) if selected_mode == "A" else 0.0

    needs_review = bool(
        chosen_residue > _RESIDUE_MAX
        or edge_support_mean < _EDGE_SUPPORT_MIN
        or ratio_deviation > _RATIO_TOLERANCE
        or missing
        or max(out_w, out_h) < _MIN_LONG_SIDE
    )

    notes: list[str] = []
    if reordered:
        notes.append("四角顺序已自动纠正")
    if selected_mode == "A":
        if ratio_deviation <= _RATIO_TOLERANCE:
            notes.append("A 类比例 1:1 达标")
        else:
            notes.append(f"A 类比例偏离 1:1 达 {ratio_deviation * 100:.2f}%（应 ≤1%）")
    else:
        notes.append(f"B 类长条砖，输出比例 {aspect_out:.3f}")
    if upscaled:
        notes.append("源图像素不足，未做插值放大；输出长边低于 1024，记未达标")
    elif max(out_w, out_h) < _MIN_LONG_SIDE:
        notes.append("输出长边低于 1024，记未达标")
    else:
        notes.append("长边 ≥1024 且非插值放大")
    if chosen_residue > _RESIDUE_MAX:
        notes.append(
            f"边缘带差异偏高（{chosen_residue:.3f}）：可能是砖缝残留或边缘破损/缺釉，按直边处理、不修补"
        )
    else:
        notes.append("边缘带差异低，砖边基本贴合；破损/缺釉不补，按直边交付")
    if edge_support_mean < _EDGE_SUPPORT_MIN:
        notes.append(f"边缘梯度支持偏低（{edge_support_mean:.3f}），四角可能没贴住砖缝")
    if missing:
        notes.append("砖被画幅裁掉（" + "/".join(missing) + "），缺边，按 best effort 交付")

    return CleanResult(
        rgb=rgb,
        width=out_w,
        height=out_h,
        mode=selected_mode,
        aspect=aspect_out,
        quad=[[round(float(x), 2), round(float(y), 2)] for x, y in final_quad],
        inset=int(round(chosen_inset)),
        border_residue_mean=chosen_residue,
        edge_support_mean=edge_support_mean,
        framing_complete=not missing,
        missing_sides=missing,
        needs_review=needs_review,
        notes=notes,
        attempts=attempts,
        refine=refine_info,
    )


def clean_tile(
    image_bytes: bytes,
    quad: Sequence[Sequence[float]],
    *,
    size: int = 1024,
    mode: str = "auto",
    ratio: float = 0.0,
    inset_tiers: Sequence[int] = (0, 8, 16, 24, 32),
    max_ssaa: int = 2,
    refine: bool = False,
    refine_radius: float = 10.0,
    refine_angle_deg: float = 0.8,
) -> CleanResult:
    """按像素坐标四角清洗一张图，返回内存中的正方形成品与质检指标。"""
    if size < 32:
        raise CleaningError("输出边长至少 32 像素")
    image = _decode(image_bytes)
    return _clean_image(
        image,
        quad,
        size=int(size),
        mode=mode,
        ratio=float(ratio),
        inset_tiers=tuple(inset_tiers),
        max_ssaa=int(max_ssaa),
        refine=refine,
        refine_radius=refine_radius,
        refine_angle_deg=refine_angle_deg,
    )


def clean_tile_normalized(
    image_bytes: bytes,
    quad_norm: Sequence[Sequence[float]],
    **kwargs,
) -> CleanResult:
    """与 :func:`clean_tile` 相同，但四角使用相对原图的 0..1 归一化坐标。"""
    image = _decode(image_bytes)
    width, height = image.size
    points = _coerce_quad(quad_norm)
    if float(points.min()) < -0.001 or float(points.max()) > 1.001:
        raise CleaningError("归一化四角必须落在 0..1 区间")
    pixels = points * np.array([float(width), float(height)], dtype=np.float64)
    return _clean_image(
        image,
        pixels,
        size=int(kwargs.pop("size", 1024)),
        mode=kwargs.pop("mode", "auto"),
        ratio=float(kwargs.pop("ratio", 0.0)),
        inset_tiers=tuple(kwargs.pop("inset_tiers", (0, 8, 16, 24, 32))),
        max_ssaa=int(kwargs.pop("max_ssaa", 2)),
        refine=bool(kwargs.pop("refine", False)),
        refine_radius=float(kwargs.pop("refine_radius", 10.0)),
        refine_angle_deg=float(kwargs.pop("refine_angle_deg", 0.8)),
    )