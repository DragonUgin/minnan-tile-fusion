"""上传入口的清洗封装：一次调用完成「四角 → 成品 PNG + 审计操作记录 + 质检摘要」。

坐标约定：外部只传相对原图的 0..1 归一化四角（与前端画布一致），
本模块负责换算成像素坐标、调用 :mod:`app.cleaning.quad` 完成几何校正，
并把结果编码为可直接写入存储的 PNG 字节；同时生成复核用 preview/edges。
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .quad import CleaningError, CleanResult, _decode, clean_tile_normalized, normalize_quad
from .refine import bilinear

_CLEANING_VERSION = "cleaning.v2"
_NORMALIZED_EPS = 1e-3


@dataclass(frozen=True)
class CleanUpload:
    """清洗产物；``png`` 是最终识别输入，``operation`` 是审计操作记录。"""

    png: bytes
    operation: dict[str, Any]
    summary: dict[str, Any]
    preview_png: bytes | None = None
    edges_png: bytes | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    refine: dict[str, Any] | None = None
    locate: dict[str, Any] | None = None
    trace: dict[str, Any] | None = None
    method: str = "manual_quad"


def validate_normalized_quad(quad: Sequence[Sequence[float]]) -> list[list[float]]:
    """校验并规范化 0..1 归一化四角，返回顺时针 TL/TR/BR/BL 顺序。"""
    try:
        ordered = normalize_quad(quad)
    except CleaningError:
        raise
    for x, y in ordered:
        if not (-_NORMALIZED_EPS <= x <= 1.0 + _NORMALIZED_EPS):
            raise CleaningError("四角横坐标必须落在 0..1 区间")
        if not (-_NORMALIZED_EPS <= y <= 1.0 + _NORMALIZED_EPS):
            raise CleaningError("四角纵坐标必须落在 0..1 区间")
    return [[min(max(x, 0.0), 1.0), min(max(y, 0.0), 1.0)] for x, y in ordered]


def clean_upload(
    image_bytes: bytes,
    quad_norm: Sequence[Sequence[float]] | None = None,
    *,
    size: int = 1024,
    mode: str = "auto",
    refine: bool = False,
    refine_radius: float = 10.0,
    want_preview: bool = True,
    want_edges: bool = True,
    clean_mode: str = "manual",
    locate_config: Any = None,
) -> CleanUpload:
    """清洗一帧上传图，返回 PNG 字节、审计操作、质检摘要与复核可视化。

    ``clean_mode="manual"`` 需要 0..1 四角；``clean_mode="auto"`` 先调用
    :mod:`app.cleaning.locate` 定位，再用本地几何链清洗。
    """
    if not image_bytes:
        raise CleaningError("图像内容为空")
    if clean_mode not in {"manual", "auto"}:
        raise CleaningError("clean_mode 只支持 manual 或 auto")
    locate_info: dict[str, Any] | None = None
    method = "manual_quad"
    if clean_mode == "auto":
        from .locate import locate_quad

        located = locate_quad(image_bytes, config=locate_config)
        width, height = _source_size(image_bytes)
        quad_pixels = located.get("snapped_quad") or located.get("quad")
        if not quad_pixels:
            raise CleaningError("自动定位未返回有效四角")
        quad = [
            [
                min(max(float(point[0]) / max(width, 1), 0.0), 1.0),
                min(max(float(point[1]) / max(height, 1), 0.0), 1.0),
            ]
            for point in quad_pixels
        ]
        method = "vlm_locate+cv_snap"
        locate_info = {
            key: located.get(key)
            for key in (
                "quad",
                "snapped_quad",
                "select_score",
                "select_key",
                "aspect",
                "edge_support",
                "residue",
                "missing_sides",
                "confidence",
                "complete",
                "note",
                "model",
                "method",
                "candidates",
            )
        }
    else:
        if quad_norm is None:
            raise CleaningError("manual 模式需要提供四角")
        quad = validate_normalized_quad(quad_norm)
    result = clean_tile_normalized(
        image_bytes,
        quad,
        size=size,
        mode=mode,
        refine=refine,
        refine_radius=refine_radius,
    )
    width, height = _source_size(image_bytes)
    buffer = io.BytesIO()
    Image.fromarray(result.rgb).save(buffer, format="PNG")
    return CleanUpload(
        png=buffer.getvalue(),
        operation=_operation_record(result, quad, width, height),
        summary=_summary(result, width, height, method=method, locate=locate_info),
        preview_png=_preview_png(image_bytes, result) if want_preview else None,
        edges_png=_edges_png(image_bytes, result) if want_edges else None,
        attempts=list(result.attempts),
        refine=result.refine,
        locate=locate_info,
        method=method,
    )


def _source_size(image_bytes: bytes) -> tuple[int, int]:
    with _decode(image_bytes) as image:
        return image.size


def _operation_record(
    result: CleanResult, quad: list[list[float]], width: int, height: int
) -> dict[str, Any]:
    """把清洗结果表达成现有操作链可理解的 perspective_rectify 记录。"""
    pixels = [
        [round(min(max(x / width, 0.0), 1.0), 6), round(min(max(y / height, 0.0), 1.0), 6)]
        for x, y in result.quad
    ]
    return {
        "type": "perspective_rectify",
        "source_quad": pixels,
        "output_size": {"width": result.width, "height": result.height},
        "interpolation": "linear",
        "border_mode": "replicate",
        "applied_by": _CLEANING_VERSION,
        "requested_quad": [list(point) for point in quad],
        "inset_px": result.inset,
        "input_size": {"width": width, "height": height},
        "refine": result.refine,
    }


def _summary(
    result: CleanResult,
    width: int,
    height: int,
    *,
    method: str = "manual_quad",
    locate: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "version": _CLEANING_VERSION,
        "method": method,
        "mode": result.mode,
        "aspect": result.aspect,
        "output_size": {"width": result.width, "height": result.height},
        "source_size": {"width": width, "height": height},
        "quad": result.quad,
        "inset_px": result.inset,
        "border_residue_mean": result.border_residue_mean,
        "edge_support_mean": result.edge_support_mean,
        "framing_complete": result.framing_complete,
        "missing_sides": list(result.missing_sides),
        "needs_review": result.needs_review,
        "notes": list(result.notes),
        "attempts": list(result.attempts),
        "refine": result.refine,
        "locate": locate,
    }


def _font(size: int = 18) -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
    except OSError:
        return ImageFont.load_default()


def _preview_png(image_bytes: bytes, result: CleanResult, max_side: int = 1600) -> bytes:
    """左：原图 + 最终四角；右：清洗成品。"""
    source = _decode(image_bytes)
    draw = ImageDraw.Draw(source)
    points = [(float(x), float(y)) for x, y in result.quad]
    width = max(2, min(source.size) // 300)
    draw.line(points + [points[0]], fill=(0, 200, 255), width=width)
    radius = max(5, min(source.size) // 160)
    for point in points:
        draw.ellipse(
            [point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius],
            fill=(255, 255, 255),
            outline=(0, 200, 255),
            width=2,
        )
    source.thumbnail((max_side // 2, max_side // 2), Image.LANCZOS)
    rectified = Image.fromarray(result.rgb)
    rectified.thumbnail((max_side // 2, max_side // 2), Image.LANCZOS)
    gap = 12
    sheet = Image.new(
        "RGB",
        (source.width + rectified.width + gap * 3, max(source.height, rectified.height) + gap * 3 + 24),
        (248, 248, 248),
    )
    sheet.paste(source, (gap, gap + 24))
    sheet.paste(rectified, (gap * 2 + source.width, gap + 24))
    painter = ImageDraw.Draw(sheet)
    font = _font(18)
    painter.text((gap, 4), "source + quad", font=font, fill=(20, 20, 20))
    painter.text((gap * 2 + source.width, 4), "rectified", font=font, fill=(20, 20, 20))
    buffer = io.BytesIO()
    sheet.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def _edges_png(
    image_bytes: bytes,
    result: CleanResult,
    *,
    band: float = 50.0,
    width: int = 900,
    height: int = 150,
) -> bytes:
    """四条边带：上侧是砖外、下侧是砖内，用于判断砖缝残留。"""
    image = _decode(image_bytes)
    arr = np.asarray(image.convert("RGB"), dtype=np.float32)
    quad = np.asarray(result.quad, dtype=np.float64)
    labels = ["TOP", "RIGHT", "BOTTOM", "LEFT"]
    strips: list[Image.Image] = []
    for index in range(4):
        p1 = quad[index]
        p2 = quad[(index + 1) % 4]
        direction = p2 - p1
        length = float(np.linalg.norm(direction))
        direction = direction / (length + 1e-9)
        normal = np.array([-direction[1], direction[0]])
        ts = np.linspace(0.02, 0.98, width) * length
        offsets = np.linspace(-band, band, height)
        points = (
            p1[None, None, :]
            + ts[:, None, None] * direction[None, None, :]
            + offsets[None, :, None] * normal[None, None, :]
        )
        xs = points[..., 0].ravel()
        ys = points[..., 1].ravel()
        inside = (
            (xs >= 0)
            & (xs <= arr.shape[1] - 1)
            & (ys >= 0)
            & (ys <= arr.shape[0] - 1)
        )
        values = np.stack(
            [bilinear(arr[..., channel], xs, ys) for channel in range(3)], axis=1
        )
        values[~inside] = 0
        strip = values.reshape(len(ts), len(offsets), 3).transpose(1, 0, 2)
        strips.append(Image.fromarray(np.clip(strip, 0, 255).astype(np.uint8)))

    pad = 24
    sheet = Image.new("RGB", (width + 130, len(strips) * (height + pad) + pad), (245, 245, 245))
    painter = ImageDraw.Draw(sheet)
    font = _font(18)
    for index, (label, strip) in enumerate(zip(labels, strips, strict=False)):
        y = pad + index * (height + pad)
        sheet.paste(strip, (120, y))
        painter.text((8, y + height // 2), label, font=font, fill=(20, 20, 20))
        painter.line(
            [(120, y + height // 2), (120 + width, y + height // 2)],
            fill=(255, 0, 0),
            width=2,
        )
    buffer = io.BytesIO()
    sheet.save(buffer, format="PNG")
    return buffer.getvalue()