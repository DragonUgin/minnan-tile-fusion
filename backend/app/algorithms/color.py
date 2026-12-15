"""颜色辅助通道：不裁切，全图 HSV H×S 双通道直方图取最小距离。

识别严格按原图（仅等比缩放）计算，不裁切任何区域。
仅作为候选展示/重排的辅助分，不参与 gate 判定与最终命中结论。
参数来自 docs/color-feasibility.md 的离线验证结论。
"""
from __future__ import annotations

import io
from collections.abc import Sequence

import numpy as np
from PIL import Image

CROP_RATIO = 0.5
HUE_BINS = 36
SAT_BINS = 16
SOG_POWER = 6.0
CHANNEL_VERSION = "full_hs_min_v1"


def rgb_from_bytes(data: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as image:
        return np.asarray(image.convert("RGB"), dtype=np.uint8)


def center_crop(rgb: np.ndarray, ratio: float = CROP_RATIO) -> np.ndarray:
    """兼容保留：识别链路不再使用，禁止在自动识别中裁切原图。"""
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError("rgb must be HxWx3")
    if not 0.0 < ratio <= 1.0:
        raise ValueError("ratio must be in (0, 1]")
    height, width = rgb.shape[:2]
    crop_h = max(1, int(round(height * ratio)))
    crop_w = max(1, int(round(width * ratio)))
    top = (height - crop_h) // 2
    left = (width - crop_w) // 2
    return rgb[top : top + crop_h, left : left + crop_w]


def shades_of_gray(rgb: np.ndarray, power: float = SOG_POWER) -> np.ndarray:
    """Shades-of-Gray(p) 白平衡；返回与原图同尺寸的 uint8 图像。"""
    working = rgb.astype(np.float64) + 1.0
    channel_mean = working.reshape(-1, 3).mean(axis=0)
    illuminant = np.power(np.power(channel_mean, power).mean(), 1.0 / power)
    gain = illuminant / channel_mean
    corrected = np.clip(working * gain, 0.0, 255.0)
    return (corrected - 1.0).astype(np.uint8)


def histogram(rgb: np.ndarray) -> np.ndarray:
    """HSV H×S 二维直方图，L1 归一化并展平。"""
    hsv = np.asarray(Image.fromarray(rgb, mode="RGB").convert("HSV"), dtype=np.uint8)
    hue_bin = hsv[:, :, 0].astype(np.int64) * HUE_BINS // 256
    sat_bin = hsv[:, :, 1].astype(np.int64) * SAT_BINS // 256
    flat = hue_bin.reshape(-1) * SAT_BINS + sat_bin.reshape(-1)
    counts = np.bincount(flat, minlength=HUE_BINS * SAT_BINS).astype(np.float64)
    total = counts.sum()
    if total > 0:
        counts /= total
    return counts


def descriptors(rgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """返回（原始直方图，白平衡直方图）双通道描述子，覆盖整幅原图。"""
    return histogram(rgb), histogram(shades_of_gray(rgb))


def bhattacharyya(left: np.ndarray, right: np.ndarray) -> float:
    coefficient = float(np.sum(np.sqrt(np.clip(left, 0.0, None) * np.clip(right, 0.0, None))))
    return float(np.sqrt(max(0.0, 1.0 - coefficient)))


def similarity_from_descriptors(
    primary: Sequence[np.ndarray], candidate: Sequence[np.ndarray]
) -> float:
    """双通道取最小距离，返回 0～1 的相似度。"""
    distances = [
        bhattacharyya(primary[i], candidate[i]) for i in range(min(len(primary), len(candidate)))
    ]
    if not distances:
        raise ValueError("descriptors must not be empty")
    return 1.0 - min(distances)


def color_similarity(primary_rgb: np.ndarray, candidate_rgb: np.ndarray) -> float:
    return similarity_from_descriptors(descriptors(primary_rgb), descriptors(candidate_rgb))