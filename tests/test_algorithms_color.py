"""颜色辅助通道单元测试（全图不裁切 + 双通道 H×S 直方图）。"""
from __future__ import annotations

import numpy as np

from app.algorithms import color


def _two_tone(left: tuple[int, int, int], right: tuple[int, int, int]) -> np.ndarray:
    image = np.zeros((64, 64, 3), dtype=np.uint8)
    image[:, :32] = left
    image[:, 32:] = right
    return image


def test_center_crop_helper_still_available():
    """center_crop 仅作为兼容工具保留，不参与识别描述子计算。"""
    image = np.zeros((40, 80, 3), dtype=np.uint8)
    image[:, :] = (10, 20, 30)
    image[10:30, 20:60] = (200, 100, 50)

    cropped = color.center_crop(image, 0.5)

    assert cropped.shape == (20, 40, 3)
    assert tuple(cropped[0, 0]) == (200, 100, 50)


def test_descriptors_use_full_image_without_cropping():
    """边缘区域不同、中心区域相同的两图，全图直方图必须不同（若裁切则会被判为相同）。"""
    base = np.zeros((64, 64, 3), dtype=np.uint8)
    base[:, :] = (30, 160, 60)
    other = base.copy()
    other[:, :16] = (200, 40, 40)

    primary, balanced = color.descriptors(base)
    other_primary, other_balanced = color.descriptors(other)

    assert not np.allclose(primary, other_primary)
    assert not np.allclose(balanced, other_balanced)
    assert color.color_similarity(base, other) < 0.999999


def test_histogram_is_l1_normalized():
    hist = color.histogram(_two_tone((200, 40, 40), (30, 160, 60)))
    assert hist.shape == (color.HUE_BINS * color.SAT_BINS,)
    assert abs(float(hist.sum()) - 1.0) < 1e-9


def test_same_image_similarity_is_one():
    image = _two_tone((200, 40, 40), (30, 160, 60))
    assert color.color_similarity(image, image) >= 0.999999


def test_different_palette_lowers_similarity():
    left = _two_tone((200, 40, 40), (30, 160, 60))
    right = _two_tone((20, 40, 200), (220, 200, 20))
    assert color.color_similarity(left, right) < 0.9


def test_shades_of_gray_preserves_uniform_image():
    image = np.full((16, 16, 3), 120, dtype=np.uint8)
    balanced = color.shades_of_gray(image)
    assert balanced.shape == image.shape
    assert balanced.dtype == np.uint8
    assert np.allclose(balanced, image, atol=1)


def test_descriptors_return_two_channels():
    primary, balanced = color.descriptors(_two_tone((200, 40, 40), (30, 160, 60)))
    assert primary.shape == balanced.shape
    assert abs(float(primary.sum()) - 1.0) < 1e-9
    assert abs(float(balanced.sum()) - 1.0) < 1e-9

def test_channel_version_marks_full_image():
    assert color.CHANNEL_VERSION == "full_hs_min_v1"