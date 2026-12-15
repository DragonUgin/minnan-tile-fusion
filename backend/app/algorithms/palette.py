"""色卡与中文色名，供文字检索构建「款|色」粒度属性表。

设计取舍：
- 只用 PIL 的确定性量化（MEDIANCUT），不引入随机种子，同一张图重复构建
  得到同一色卡，避免属性表随构建抖动。
- 色名是检索用的粗分类，不是专业色彩命名，也不作为质量结论。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

PALETTE_SIZE = 5
_SAMPLE_SIZE = 224


def square_crop(rgb: np.ndarray) -> np.ndarray:
    """居中裁成正方形，避免非方形照片把色卡拉偏。"""
    height, width = rgb.shape[:2]
    if height == width:
        return rgb
    side = min(height, width)
    top = (height - side) // 2
    left = (width - side) // 2
    return rgb[top : top + side, left : left + side]


def color_name(hexstr: str) -> str:
    """hex 颜色转中文粗色名；无法解析时返回 ``?``。"""
    try:
        raw = hexstr.lstrip("#")
        r, g, b = (int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
    except (ValueError, IndexError):
        return "?"
    max_channel = max(r, g, b)
    min_channel = min(r, g, b)
    value = max_channel
    saturation = 0.0 if max_channel == 0 else (max_channel - min_channel) / max_channel
    if value < 0.28:
        return "黑"
    if saturation < 0.12:
        return "白" if value > 0.80 else "灰"
    if max_channel == r:
        hue = 60 * ((g - b) / (max_channel - min_channel) % 6)
    elif max_channel == g:
        hue = 60 * ((b - r) / (max_channel - min_channel) + 2)
    else:
        hue = 60 * ((r - g) / (max_channel - min_channel) + 4)
    if saturation < 0.22 and value > 0.72 and 25 <= hue <= 65:
        return "米"
    if hue < 16 or hue >= 345:
        return "红"
    if hue < 42:
        return "橙"
    if hue < 70:
        return "黄"
    if hue < 160:
        return "绿"
    if hue < 200:
        return "青"
    if hue < 250:
        return "蓝"
    if hue < 290:
        return "紫"
    return "粉"


def swatch_of_rgb(rgb: np.ndarray, k: int = PALETTE_SIZE) -> list[str]:
    """返回按面积从大到小排列的 k 个 hex 色卡。"""
    if rgb.ndim != 3 or rgb.shape[2] < 3:
        raise ValueError("rgb 必须是 HxWx3")
    cropped = square_crop(np.asarray(rgb, dtype=np.uint8)[..., :3])
    image = Image.fromarray(np.ascontiguousarray(cropped))
    image = image.resize((_SAMPLE_SIZE, _SAMPLE_SIZE), Image.LANCZOS)
    quantized = image.quantize(colors=k, method=Image.Quantize.MEDIANCUT)
    palette = quantized.getpalette() or []
    counts = quantized.getcolors() or []
    swatch: list[str] = []
    for _count, index in sorted(counts, key=lambda item: item[0], reverse=True)[:k]:
        offset = int(index) * 3
        if offset + 2 >= len(palette):
            continue
        swatch.append(
            f"#{palette[offset]:02x}{palette[offset + 1]:02x}{palette[offset + 2]:02x}"
        )
    return swatch


def color_names_of(swatch: list[str], limit: int = 2) -> list[str]:
    """把色卡转成去重后的中文色名，最多保留 ``limit`` 个。"""
    names: list[str] = []
    for hexstr in swatch:
        name = color_name(hexstr)
        if name and name != "?" and name not in names:
            names.append(name)
        if len(names) >= limit:
            break
    return names