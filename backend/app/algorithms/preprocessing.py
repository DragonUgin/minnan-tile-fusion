"""输入规范化与质量门控。

真实解码（不信任扩展名）→ 格式/像素/字节限制 → EXIF 方向规范化 →
灰度/透明处理 → 限制工作边长 → 白底合成 → 结构化质量报告。
工作色彩空间统一 RGB；OpenCV 需要灰度时显式转换。
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import ImageConfig
from .dto import QualityReport, WarningItem, WorkingImage
from .errors import (
    WARN_BLUR_SUSPECTED,
    WARN_EXPOSURE_SUSPECTED,
    WARN_GRAYSCALE_NO_COLOR,
    ImageDecodeError,
    ImagePixelLimitError,
    ImageTooLargeError,
    ImageUnsupportedError,
)

SUPPORTED_FORMATS = {"JPEG", "PNG", "TIFF", "BMP", "WEBP"}
_GRAYSCALE_MODES = {"1", "L", "I", "I;16", "F"}


@dataclass
class SourceImage:
    """EXIF 规范化后的源图（RGB 或 RGBA），原图字节不在此修改。"""

    image: Image.Image
    source_format: str
    exif_orientation: int | None = None
    exif_transposed: bool = False
    grayscale_source: bool = False
    had_alpha: bool = False
    warnings: list[WarningItem] = field(default_factory=list)


def decode_source(data: bytes, config: ImageConfig) -> SourceImage:
    """真实解码并做字节/格式/像素安全检查。多页 TIFF 未明确策略前拒绝。"""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ImageDecodeError("输入必须为图像字节")
    raw = bytes(data)
    if len(raw) > config.max_bytes:
        raise ImageTooLargeError(
            "图像字节超过限制", {"bytes": len(raw), "max_bytes": config.max_bytes}
        )
    try:
        with Image.open(io.BytesIO(raw)) as probe:
            source_format = (probe.format or "").upper()
            if source_format not in SUPPORTED_FORMATS:
                raise ImageUnsupportedError(
                    "不支持的图像格式", {"detected_format": source_format or "unknown"}
                )
            if getattr(probe, "n_frames", 1) > 1:
                raise ImageUnsupportedError(
                    "多页 TIFF/多帧图像策略未明确，拒绝静默选页",
                    {"detected_format": source_format, "n_frames": probe.n_frames},
                )
            width, height = probe.size
            if width <= 0 or height <= 0 or width * height > config.max_pixels:
                raise ImagePixelLimitError(
                    "解码像素超过限制",
                    {"width": width, "height": height, "max_pixels": config.max_pixels},
                )
            orientation = None
            try:
                orientation = probe.getexif().get(274)
            except Exception:  # EXIF 损坏不阻断解码，记录为无方向
                orientation = None
            transposed = ImageOps.exif_transpose(probe)
            if transposed is None:  # 兼容旧版 Pillow 无方向时返回 None
                transposed = probe
            transposed.load()
            image = transposed.copy()
    except UnidentifiedImageError as exc:
        raise ImageDecodeError("无法按真实内容解码图像") from exc
    except (ImageTooLargeError, ImagePixelLimitError, ImageUnsupportedError):
        raise
    except Exception as exc:
        raise ImageDecodeError("图像解码失败", {"reason": type(exc).__name__}) from exc

    original_mode = image.mode
    grayscale_source = original_mode in _GRAYSCALE_MODES or original_mode in {"LA", "La"}
    had_alpha = original_mode in ("RGBA", "RGBa", "LA", "La") or (
        original_mode == "P" and "transparency" in image.info
    )
    if original_mode in ("RGBA", "RGBa", "LA", "La") or had_alpha:
        image = image.convert("RGBA")
    elif original_mode in _GRAYSCALE_MODES:
        image = image.convert("L").convert("RGB")
    elif image.mode != "RGB":
        image = image.convert("RGB")
    return SourceImage(
        image=image,
        source_format=source_format,
        exif_orientation=orientation if isinstance(orientation, int) else None,
        exif_transposed=bool(orientation and orientation != 1),
        grayscale_source=grayscale_source,
        had_alpha=had_alpha,
    )


def normalize_upload_image(data: bytes) -> tuple[bytes, dict[str, Any]]:
    """把 MPO / 多帧 JPEG 归一化为单帧 JPEG 兼容格式。

    微信保存的 .jpg 有时实际是 MPO：文件里包含 2 张以上图片。系统不静默猜图，
    在入库前显式取第一帧并转成单帧 JPEG；普通 JPEG/PNG 原样返回。
    """
    try:
        with Image.open(io.BytesIO(data)) as probe:
            detected = (probe.format or "").upper()
            frames = int(getattr(probe, "n_frames", 1) or 1)
            if detected != "MPO" and not (detected == "JPEG" and frames > 1):
                return data, {"source_format": detected, "source_frames": frames, "converted": False}
            probe.seek(0)
            frame = ImageOps.exif_transpose(probe)
            if frame is None:
                frame = probe
            frame = frame.convert("RGB")
            buffer = io.BytesIO()
            frame.save(buffer, format="JPEG", quality=95, subsampling=0)
            return buffer.getvalue(), {
                "source_format": detected,
                "source_frames": frames,
                "converted": True,
                "converted_format": "JPEG",
            }
    except Exception:  # 交给存储层给出标准解码错误
        return data, {"source_format": "unknown", "source_frames": 1, "converted": False}


def source_from_array(rgb: np.ndarray, *, grayscale_source: bool = False) -> SourceImage:
    """从内存 RGB 数组构造源图（合成数据训练/评估入口，仍走相同预处理）。"""
    arr = np.asarray(rgb)
    if arr.ndim != 3 or arr.shape[2] != 3 or arr.dtype != np.uint8:
        raise ImageDecodeError("rgb 必须为 (H,W,3) uint8 数组")
    if arr.shape[0] <= 0 or arr.shape[1] <= 0:
        raise ImageDecodeError("rgb 数组尺寸必须为正")
    return SourceImage(
        image=Image.fromarray(arr),
        source_format="raw-rgb",
        grayscale_source=grayscale_source,
    )


def prepare_working_image(
    source: SourceImage,
    config: ImageConfig,
    *,
    rendered: Image.Image | None = None,
) -> WorkingImage:
    """限制工作边长、白底合成并输出结构化质量报告。

    ``rendered`` 为操作链渲染结果（可含透明通道）时替代源图进入工作流。
    """
    image = rendered if rendered is not None else source.image
    src_w, src_h = image.size
    if src_w <= 0 or src_h <= 0 or src_w * src_h > config.max_pixels:
        raise ImagePixelLimitError(
            "工作输入像素超过限制", {"width": src_w, "height": src_h}
        )
    scale = min(1.0, config.max_working_side / float(max(src_w, src_h)))
    if scale < 1.0:
        new_size = (max(1, round(src_w * scale)), max(1, round(src_h * scale)))
        image = image.resize(new_size, Image.LANCZOS)
    if image.mode == "RGBA":
        background = Image.new("RGBA", image.size, tuple(config.composite_background) + (255,))
        image = Image.alpha_composite(background, image).convert("RGB")
    elif image.mode != "RGB":
        image = image.convert("RGB")
    rgb = np.ascontiguousarray(np.asarray(image, dtype=np.uint8))
    quality = _build_quality_report(source, image, rgb, config, scale)
    warnings = list(source.warnings)
    if quality.grayscale_source:
        warnings.append(
            WarningItem(
                WARN_GRAYSCALE_NO_COLOR,
                "灰度输入无真实色度信息，HSV 颜色特征置零，不伪造彩色证据",
            )
        )
    if quality.blur_warning:
        warnings.append(
            WarningItem(
                WARN_BLUR_SUSPECTED,
                "模糊指标低于标定前默认阈值，建议人工复核",
                {"blur_score": quality.blur_score, "metric": quality.blur_metric},
            )
        )
    if quality.exposure_warning:
        warnings.append(
            WarningItem(
                WARN_EXPOSURE_SUSPECTED,
                "过曝/欠曝比例超过标定前默认阈值，建议人工复核",
                {
                    "overexposed_ratio": quality.overexposed_ratio,
                    "underexposed_ratio": quality.underexposed_ratio,
                },
            )
        )
    return WorkingImage(rgb=rgb, quality=quality, warnings=warnings)


def _build_quality_report(
    source: SourceImage, image: Image.Image, rgb: np.ndarray, config: ImageConfig, scale: float
) -> QualityReport:
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    total = int(gray.size)
    overexposed = float(np.mean(gray >= config.overexposed_threshold))
    underexposed = float(np.mean(gray <= config.underexposed_threshold))
    blur_score = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    if not np.isfinite(blur_score):
        blur_score = 0.0
    w, h = image.size
    return QualityReport(
        decode_ok=True,
        source_format=source.source_format,
        source_width=source.image.size[0],
        source_height=source.image.size[1],
        working_width=w,
        working_height=h,
        channels=3,
        total_pixels=total,
        exif_orientation=source.exif_orientation,
        exif_transposed=source.exif_transposed,
        had_alpha=source.had_alpha or image.mode == "RGBA",
        grayscale_source=source.grayscale_source,
        color_evidence=not source.grayscale_source,
        composite_background=tuple(config.composite_background),
        working_scale=scale,
        gray_min=int(gray.min()),
        gray_max=int(gray.max()),
        gray_p01=float(np.percentile(gray, 1)),
        gray_p99=float(np.percentile(gray, 99)),
        overexposed_ratio=overexposed,
        underexposed_ratio=underexposed,
        blur_score=blur_score,
        blur_warning=blur_score < config.blur_warning_threshold,
        exposure_warning=(
            overexposed >= config.exposure_warning_ratio
            or underexposed >= config.exposure_warning_ratio
        ),
    )