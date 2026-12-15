"""清洗辅助阶段：坐标参考图、候选框与局部放大（纯内存）。

移植自清洗层 v1.1 的 ``service/server.py``（``ep_prepare`` / ``ep_propose`` /
``ep_zoom``）与 ``src/hz.py`` 的绘制函数，去掉了 job 目录与 HTTP 依赖。
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .refine import edge_support, gradient_maps


@dataclass(frozen=True)
class PrepareResult:
    width: int
    height: int
    image_png: bytes
    ruler_png: bytes
    grid_png: bytes
    grid_fine_png: bytes


def _font(size: int = 18) -> ImageFont.ImageFont:
    try:
        return ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", size)
    except OSError:
        return ImageFont.load_default()


def _decode(image_bytes: bytes) -> Image.Image:
    return Image.open(io.BytesIO(image_bytes)).convert("RGB")


def _encode(image: Image.Image, fmt: str = "PNG", **kwargs) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format=fmt, **kwargs)
    return buffer.getvalue()


def _thumb(image: Image.Image, max_side: int = 1400) -> Image.Image:
    copy = image.copy()
    copy.thumbnail((max_side, max_side), Image.LANCZOS)
    return copy


def _draw_grid(image: Image.Image, step: float, max_side: int = 1400) -> Image.Image:
    view = _thumb(image, max_side)
    painter = ImageDraw.Draw(view, "RGBA")
    width, height = view.size
    font = _font(14)
    x = 0.0
    while x <= 1.0:
        px = int(round(x * width))
        painter.line([(px, 0), (px, height)], fill=(0, 160, 255, 160), width=1)
        if abs(x * 10 - round(x * 10)) < 1e-6:
            painter.text((min(px + 2, width - 42), 2), f"{x:.1f}", font=font, fill=(255, 255, 0, 255))
        x += step
    y = 0.0
    while y <= 1.0:
        py = int(round(y * height))
        painter.line([(0, py), (width, py)], fill=(0, 160, 255, 160), width=1)
        if abs(y * 10 - round(y * 10)) < 1e-6:
            painter.text((2, min(py + 1, height - 18)), f"{y:.1f}", font=font, fill=(255, 255, 0, 255))
        y += step
    return view


def _draw_ruler(image: Image.Image, max_side: int = 1600) -> Image.Image:
    view = _thumb(image, max_side)
    painter = ImageDraw.Draw(view)
    width, height = view.size
    font = _font(14)
    step = max(50, max(width, height) // 8)
    for x in range(0, width, step):
        painter.line([(x, 0), (x, 14)], fill=(255, 0, 0), width=2)
        painter.text((x + 2, 16), str(int(x * image.width / width)), font=font, fill=(255, 0, 0))
    for y in range(0, height, step):
        painter.line([(0, y), (14, y)], fill=(255, 0, 0), width=2)
        painter.text((16, y + 1), str(int(y * image.height / height)), font=font, fill=(255, 0, 0))
    return view


def prepare(image_bytes: bytes) -> PrepareResult:
    """生成原图、像素刻度尺、5%/2% 网格。"""
    image = _decode(image_bytes)
    return PrepareResult(
        width=image.width,
        height=image.height,
        image_png=_encode(image, "PNG"),
        ruler_png=_encode(_draw_ruler(image), "JPEG", quality=88),
        grid_png=_encode(_draw_grid(image, 0.05), "JPEG", quality=88),
        grid_fine_png=_encode(_draw_grid(image, 0.02), "JPEG", quality=88),
    )


def _peaks(values: np.ndarray, min_dist: int, topn: int = 10) -> list[int]:
    indices = [
        index
        for index in range(2, len(values) - 2)
        if values[index] == values[index - 2 : index + 3].max()
    ]
    indices.sort(key=lambda index: -float(values[index]))
    result: list[int] = []
    for index in indices:
        if all(abs(index - kept) >= min_dist for kept in result):
            result.append(index)
        if len(result) >= topn:
            break
    return sorted(result)


def _rect_candidates(gx: np.ndarray, gy: np.ndarray, width: int, height: int) -> list[list[int]]:
    column = np.abs(gx).mean(axis=0)
    row = np.abs(gy).mean(axis=1)
    xs = _peaks(column, max(8, int(0.04 * width)))
    ys = _peaks(row, max(8, int(0.04 * height)))
    scored: list[tuple[float, list[int]]] = []
    for a in range(len(xs)):
        for b in range(a + 1, len(xs)):
            x0, x1 = sorted((xs[a], xs[b]))
            if x1 - x0 < 0.25 * width:
                continue
            for c in range(len(ys)):
                for d in range(c + 1, len(ys)):
                    y0, y1 = sorted((ys[c], ys[d]))
                    if y1 - y0 < 0.25 * height:
                        continue
                    cx = (x0 + x1) / 2 / width
                    cy = (y0 + y1) / 2 / height
                    central = max(0.2, 1 - abs(cx - 0.5) - abs(cy - 0.5))
                    edge = float(column[x0] + column[x1] + row[y0] + row[y1])
                    scored.append(
                        (
                            (x1 - x0) * (y1 - y0) / (width * height) * (0.5 + edge) * central,
                            [x0, y0, x1, y1],
                        )
                    )
    scored.sort(key=lambda item: -item[0])
    output: list[list[int]] = []
    for _, box in scored:
        if all(sum(abs(box[i] - old[i]) for i in range(4)) > 0.08 * width for old in output):
            output.append(box)
        if len(output) >= 10:
            break
    return output


def propose(image_bytes: bytes) -> dict[str, Any]:
    """CV 候选框：从梯度投影产生 2%–25% 内缩的矩形候选。"""
    image = _decode(image_bytes)
    width, height = image.size
    gray = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
    gx, gy = gradient_maps(gray)
    candidates: list[dict[str, Any]] = []
    for box in _rect_candidates(gx, gy, width, height):
        x0, y0, x1, y1 = box
        quad = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
        supports = []
        for index in range(4):
            p1 = quad[index]
            p2 = quad[(index + 1) % 4]
            supports.append(edge_support(gx, gy, p1, p2)["support"])
        candidates.append(
            {
                "quad": quad,
                "box": box,
                "edge_support_mean": round(float(np.mean(supports)), 4),
                "area_ratio": round((x1 - x0) * (y1 - y0) / (width * height), 4),
            }
        )
    candidates.sort(key=lambda item: -item["edge_support_mean"])
    preview = _thumb(image, 1400)
    painter = ImageDraw.Draw(preview)
    scale_x = preview.width / width
    scale_y = preview.height / height
    for item in candidates[:5]:
        x0, y0, x1, y1 = item["box"]
        painter.rectangle(
            [x0 * scale_x, y0 * scale_y, x1 * scale_x, y1 * scale_y],
            outline=(0, 220, 255),
            width=2,
        )
    return {
        "width": width,
        "height": height,
        "candidates": candidates,
        "preview_png": _encode(preview, "JPEG", quality=88),
    }


def zoom(
    image_bytes: bytes,
    box: list[int] | tuple[int, int, int, int],
    *,
    scale: float = 2.0,
    step: int = 25,
    max_side: int = 1400,
) -> bytes:
    """裁剪 ROI 并放大，叠加像素网格。"""
    image = _decode(image_bytes)
    x0, y0, x1, y1 = [int(value) for value in box]
    x0 = max(0, min(x0, image.width - 1))
    y0 = max(0, min(y0, image.height - 1))
    x1 = max(x0 + 1, min(x1, image.width))
    y1 = max(y0 + 1, min(y1, image.height))
    crop = image.crop((x0, y0, x1, y1))
    crop = crop.resize(
        (max(1, int(crop.width * scale)), max(1, int(crop.height * scale))),
        Image.LANCZOS,
    )
    crop.thumbnail((max_side, max_side), Image.LANCZOS)
    painter = ImageDraw.Draw(crop)
    for x in range(0, crop.width, max(5, step)):
        painter.line([(x, 0), (x, crop.height)], fill=(0, 200, 255), width=1)
    for y in range(0, crop.height, max(5, step)):
        painter.line([(0, y), (crop.width, y)], fill=(0, 200, 255), width=1)
    return _encode(crop, "JPEG", quality=90)