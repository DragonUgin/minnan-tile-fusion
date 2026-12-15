"""操作链渲染与自动四点建议。

支持 crop_rect / rotate（任意角）/ rotate_90 / mask_rect / mask_polygon /
perspective_rectify / perspective_suggestion_applied（仅审计标记）。
坐标均为相对该操作输入画布的 [0,1] 标准化值；操作按数组顺序执行。
遮罩以透明有效区表达，派生工作图保留 RGBA，算法输入再按配置合成底色。
"""
from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageOps

from .config import ImageConfig
from .dto import PerspectiveSuggestion, RenderedOperation, WarningItem
from .errors import (
    WARN_PERSPECTIVE_UNAVAILABLE,
    AlgorithmError,
    GeometryValidationError,
    OperationRenderError,
)
from .geometry import denormalize, normalize, validate_polygon, validate_quad, validate_rect

_INTERPOLATION = {
    "nearest": cv2.INTER_NEAREST,
    "linear": cv2.INTER_LINEAR,
    "cubic": cv2.INTER_CUBIC,
}
_BORDER_MODE = {"constant": cv2.BORDER_CONSTANT, "replicate": cv2.BORDER_REPLICATE}


def render_operation_chain(
    source: Image.Image,
    operations: Sequence[dict[str, Any]] | None,
    config: ImageConfig,
) -> tuple[Image.Image, list[RenderedOperation]]:
    """按顺序渲染操作链，返回 RGBA 派生图与规范化操作记录。"""
    image = source.convert("RGBA")
    records: list[RenderedOperation] = []
    if operations is None:
        return image, records
    if not isinstance(operations, (list, tuple)):
        raise GeometryValidationError("operation_chain 必须为操作数组")
    for index, op in enumerate(operations):
        if not isinstance(op, dict) or "type" not in op:
            raise GeometryValidationError(f"操作[{index}] 必须为含 type 的对象")
        op_type = op["type"]
        in_w, in_h = image.size
        try:
            if op_type == "crop_rect":
                image, params = _crop(image, op, config)
            elif op_type == "rotate":
                image, params = _rotate(image, op)
            elif op_type == "rotate_90":
                image, params = _rotate_90(image, op)
            elif op_type == "mask_rect":
                image, params = _mask_rect(image, op)
            elif op_type == "mask_polygon":
                image, params = _mask_polygon(image, op)
            elif op_type == "perspective_rectify":
                image, params = _perspective_rectify(image, op, config)
            elif op_type == "perspective_suggestion_applied":
                params = _audit_suggestion_applied(op)
            else:
                raise GeometryValidationError(
                    f"不支持的操作类型: {op_type}", {"index": index}
                )
        except AlgorithmError:
            raise
        except Exception as exc:
            raise OperationRenderError(
                f"操作链第 {index} 步渲染失败",
                {"index": index, "type": op_type, "reason": type(exc).__name__},
            ) from exc
        out_w, out_h = image.size
        if out_w <= 0 or out_h <= 0 or out_w * out_h > config.max_render_pixels:
            raise OperationRenderError(
                "操作链输出尺寸超过限制",
                {"index": index, "width": out_w, "height": out_h},
            )
        records.append(
            RenderedOperation(
                index=index,
                type=op_type,
                input_size=(in_w, in_h),
                output_size=(out_w, out_h),
                params=params,
                audit_only=(op_type == "perspective_suggestion_applied"),
            )
        )
    return image, records


def _crop(image: Image.Image, op: dict, config: ImageConfig) -> tuple[Image.Image, dict]:
    rect = validate_rect(op.get("rect"))
    w, h = image.size
    left = int(round(rect["x"] * w))
    top = int(round(rect["y"] * h))
    right = int(round((rect["x"] + rect["width"]) * w))
    bottom = int(round((rect["y"] + rect["height"]) * h))
    left, right = max(0, min(left, w - 1)), max(1, min(right, w))
    top, bottom = max(0, min(top, h - 1)), max(1, min(bottom, h))
    if right - left < 1 or bottom - top < 1:
        raise GeometryValidationError("crop_rect 像素尺寸必须至少为 1")
    area_ratio = ((right - left) * (bottom - top)) / float(w * h)
    if area_ratio < config.min_crop_area_ratio:
        raise GeometryValidationError(
            "crop_rect 面积小于配置最小值", {"area_ratio": area_ratio}
        )
    return image.crop((left, top, right, bottom)), {"rect": rect}


def _rotate(image: Image.Image, op: dict) -> tuple[Image.Image, dict]:
    angle = op.get("angle_degrees")
    if isinstance(angle, bool) or not isinstance(angle, (int, float)) or not math.isfinite(angle):
        raise GeometryValidationError("rotate.angle_degrees 必须为有限数值")
    direction = op.get("direction", "clockwise")
    if direction not in ("clockwise", "counterclockwise"):
        raise GeometryValidationError("rotate.direction 仅支持 clockwise/counterclockwise")
    expand = op.get("expand_canvas", True)
    if not isinstance(expand, bool):
        raise GeometryValidationError("rotate.expand_canvas 必须为布尔值")
    # 契约默认顺时针正角；PIL rotate 正角为逆时针
    pil_angle = -float(angle) if direction == "clockwise" else float(angle)
    rotated = image.rotate(
        pil_angle,
        expand=expand,
        resample=Image.BICUBIC,
        fillcolor=(0, 0, 0, 0),
    )
    return rotated, {
        "angle_degrees": float(angle),
        "direction": direction,
        "expand_canvas": expand,
    }


def _rotate_90(image: Image.Image, op: dict) -> tuple[Image.Image, dict]:
    turns = op.get("quarter_turns")
    if isinstance(turns, bool) or not isinstance(turns, int):
        raise GeometryValidationError("rotate_90.quarter_turns 必须为整数")
    normalized = turns % 4  # 顺时针步进
    mapping = {
        0: None,
        1: Image.ROTATE_270,  # PIL ROTATE_270 == 顺时针 90°
        2: Image.ROTATE_180,
        3: Image.ROTATE_90,
    }
    method = mapping[normalized]
    rotated = image.transpose(method) if method is not None else image.copy()
    return rotated, {"quarter_turns": normalized}


def _apply_mask(image: Image.Image, mask: Image.Image, mode: str) -> Image.Image:
    if mode == "remove":
        mask = ImageOps.invert(mask)
    alpha = ImageChops.multiply(image.getchannel("A"), mask)
    result = image.copy()
    result.putalpha(alpha)
    return result


def _mask_rect(image: Image.Image, op: dict) -> tuple[Image.Image, dict]:
    mode = op.get("mode")
    if mode not in ("keep", "remove"):
        raise GeometryValidationError("mask_rect.mode 仅支持 keep/remove")
    rect = validate_rect(op.get("rect"))
    w, h = image.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.rectangle(
        [
            rect["x"] * w,
            rect["y"] * h,
            (rect["x"] + rect["width"]) * w,
            (rect["y"] + rect["height"]) * h,
        ],
        fill=255,
    )
    return _apply_mask(image, mask, mode), {"mode": mode, "rect": rect}


def _mask_polygon(image: Image.Image, op: dict) -> tuple[Image.Image, dict]:
    mode = op.get("mode")
    if mode not in ("keep", "remove"):
        raise GeometryValidationError("mask_polygon.mode 仅支持 keep/remove")
    points = validate_polygon(op.get("points"), "mask_polygon.points")
    w, h = image.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    draw.polygon(denormalize(points, w, h), fill=255)
    return _apply_mask(image, mask, mode), {
        "mode": mode,
        "points": [list(p) for p in points],
    }


def _perspective_rectify(
    image: Image.Image, op: dict, config: ImageConfig
) -> tuple[Image.Image, dict]:
    quad = validate_quad(op.get("source_quad"))
    size = op.get("output_size")
    if not isinstance(size, dict) or set(size) != {"width", "height"}:
        raise GeometryValidationError("perspective_rectify.output_size 必须含 width/height")
    out_w, out_h = size["width"], size["height"]
    if (
        isinstance(out_w, bool)
        or isinstance(out_h, bool)
        or not isinstance(out_w, int)
        or not isinstance(out_h, int)
        or out_w < 1
        or out_h < 1
        or out_w * out_h > config.max_render_pixels
    ):
        raise GeometryValidationError("perspective_rectify.output_size 超出允许范围")
    interpolation = op.get("interpolation", "linear")
    border_mode = op.get("border_mode", "constant")
    if interpolation not in _INTERPOLATION or border_mode not in _BORDER_MODE:
        raise GeometryValidationError("不支持的插值或边界模式")
    w, h = image.size
    src = np.float32(denormalize(quad, w, h))
    dst = np.float32([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]])
    matrix = cv2.getPerspectiveTransform(src, dst)
    if not np.all(np.isfinite(matrix)):
        raise GeometryValidationError("单应矩阵非有限，四点退化")
    rgba = np.asarray(image, dtype=np.uint8)
    warped = cv2.warpPerspective(
        rgba,
        matrix,
        (out_w, out_h),
        flags=_INTERPOLATION[interpolation],
        borderMode=_BORDER_MODE[border_mode],
        borderValue=(0, 0, 0, 0),
    )
    params = {
        "source_quad": [list(p) for p in quad],
        "output_size": {"width": out_w, "height": out_h},
        "interpolation": interpolation,
        "border_mode": border_mode,
        "input_size": {"width": w, "height": h},
    }
    return Image.fromarray(warped), params


def _audit_suggestion_applied(op: dict) -> dict:
    suggestion_id = op.get("suggestion_id")
    if not isinstance(suggestion_id, str) or not suggestion_id:
        raise GeometryValidationError("perspective_suggestion_applied.suggestion_id 必需")
    quad = validate_quad(op.get("source_quad"))
    return {
        "suggestion_id": suggestion_id,
        "source_quad": [list(p) for p in quad],
        "note": "仅审计标记：自动建议经人工接受/调整，不隐式改变像素",
    }


def suggest_perspective(
    image: Image.Image, *, min_quad_area_ratio: float = 0.2
) -> tuple[PerspectiveSuggestion | None, list[WarningItem]]:
    """基于边缘轮廓的自动四点建议；失败返回 None + 警告，不伪造四点。"""
    rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    height, width = rgb.shape[:2]
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blurred, 40, 120)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_quad_area_ratio * width * height:
            continue
        perimeter = cv2.arcLength(contour, True)
        for ratio in (0.02, 0.04, 0.06, 0.08):
            approx = cv2.approxPolyDP(contour, ratio * perimeter, True)
            if len(approx) != 4 or not cv2.isContourConvex(approx):
                continue
            pts = approx.reshape(4, 2).astype(float)
            sums = pts[:, 0] + pts[:, 1]
            diffs = pts[:, 0] - pts[:, 1]
            ordered = [
                pts[int(np.argmin(sums))],  # 左上
                pts[int(np.argmax(diffs))],  # 右上
                pts[int(np.argmax(sums))],  # 右下
                pts[int(np.argmin(diffs))],  # 左下
            ]
            try:
                quad = validate_quad(normalize(ordered, width, height))
            except AlgorithmError:
                continue
            suggestion = PerspectiveSuggestion(
                suggestion_id=uuid.uuid4().hex,
                source_quad=quad,
                basis={
                    "method": "canny_largest_convex_quad/v1",
                    "contour_area_ratio": float(area / (width * height)),
                    "approx_epsilon_ratio": ratio,
                },
            )
            return suggestion, []
    return None, [
        WarningItem(
            WARN_PERSPECTIVE_UNAVAILABLE,
            "未找到满足几何校验的四点建议，不自动生成伪造四点",
            {"method": "canny_largest_convex_quad/v1", "min_quad_area_ratio": min_quad_area_ratio},
        )
    ]