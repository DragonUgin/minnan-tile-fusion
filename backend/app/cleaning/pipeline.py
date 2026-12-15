"""上传入口的清洗封装：一次调用完成「四角 → 成品 PNG + 审计操作记录 + 质检摘要」。

坐标约定：外部只传相对原图的 0..1 归一化四角（与前端画布一致），
本模块负责换算成像素坐标、调用 :mod:`app.cleaning.quad` 完成几何校正，
并把结果编码为可直接写入存储的 PNG 字节。
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from PIL import Image

from .quad import CleaningError, CleanResult, clean_tile_normalized, normalize_quad

_CLEANING_VERSION = "cleaning.v1"
_NORMALIZED_EPS = 1e-3


@dataclass(frozen=True)
class CleanUpload:
    """清洗产物；``png`` 是最终识别输入，``operation`` 是审计操作记录。"""

    png: bytes
    operation: dict[str, Any]
    summary: dict[str, Any]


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
    quad_norm: Sequence[Sequence[float]],
    *,
    size: int = 1024,
    mode: str = "auto",
) -> CleanUpload:
    """清洗一帧上传图，返回 PNG 字节、审计操作与质检摘要。"""
    if not image_bytes:
        raise CleaningError("图像内容为空")
    quad = validate_normalized_quad(quad_norm)
    result = clean_tile_normalized(image_bytes, quad, size=size, mode=mode)
    width, height = _source_size(image_bytes)
    buffer = io.BytesIO()
    Image.fromarray(result.rgb).save(buffer, format="PNG")
    return CleanUpload(
        png=buffer.getvalue(),
        operation=_operation_record(result, quad, width, height),
        summary=_summary(result, width, height),
    )


def _source_size(image_bytes: bytes) -> tuple[int, int]:
    from .quad import _decode

    with _decode(image_bytes) as image:
        return image.size


def _operation_record(
    result: CleanResult, quad: list[list[float]], width: int, height: int
) -> dict[str, Any]:
    """把清洗结果表达成现有操作链可理解的 perspective_rectify 记录。

    像素实际由清洗模块的双线性重采样产生（``border_mode=replicate`` 对应越界钳制），
    这里记录的是最终内缩四角与输出尺寸，保证「读取任一版资产即可复现当时几何」。
    """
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
    }


def _summary(result: CleanResult, width: int, height: int) -> dict[str, Any]:
    return {
        "version": _CLEANING_VERSION,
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
    }