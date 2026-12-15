"""程序化合成几何图案数据生成器。

图案为抽象几何族（环/放射/网格/棋盘/菱形/波浪/星形/十字/斜纹/螺旋/点阵/拱弧），
不对应任何真实闽南花砖；不复制、不读取任何原始素材目录。
按 physical_tile_id / capture_batch_id 隔离 train/validation/test；
unknown 类独立家族，仅用于 validation（FAR 标定）与 test（FAR 评估）。
变体：normal、rotated、perspective、blur_exposure、low_texture。
"""
from __future__ import annotations

import hashlib
import math
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .dataset import SampleRecord
from .errors import ModelBuildError

FAMILIES = (
    "rings",
    "radial",
    "grid",
    "checker",
    "diamond",
    "waves",
    "star",
    "cross",
    "lattice",
    "spiral",
    "dots",
    "arches",
)

TRAIN_VARIANTS = ("normal", "normal", "rotated")
VALIDATION_VARIANTS = ("normal", "rotated", "perspective", "blur_exposure")
TEST_VARIANTS = ("normal", "rotated", "perspective", "blur_exposure", "low_texture")

_PALETTE = (
    (196, 74, 63),
    (38, 102, 148),
    (222, 165, 62),
    (70, 130, 96),
    (122, 82, 140),
    (190, 110, 52),
    (52, 120, 130),
    (150, 60, 90),
    (90, 110, 60),
    (60, 70, 120),
    (170, 130, 70),
    (100, 80, 70),
)
_BACKGROUND = (238, 234, 226)


def _jitter_color(color: tuple[int, int, int], rng: np.random.Generator, amount: int = 10):
    return tuple(int(np.clip(c + rng.integers(-amount, amount + 1), 0, 255)) for c in color)


def _render_base(
    family: str, size: int, fg: tuple[int, int, int], ac: tuple[int, int, int], param: int
) -> Image.Image:
    """渲染抽象几何族基础图；fg/ac 为主色/强调色，param 控制族内参数。"""
    image = Image.new("RGB", (size, size), _BACKGROUND)
    draw = ImageDraw.Draw(image)
    c = size / 2.0
    lw = max(2, size // 64)
    margin = size // 16

    if family == "rings":
        n = 3 + param % 4
        for i in range(n, 0, -1):
            radius = (size / 2 - margin) * i / n
            color = fg if i % 2 else ac
            draw.ellipse([c - radius, c - radius, c + radius, c + radius], fill=color)
    elif family == "radial":
        n = 6 + 2 * (param % 5)
        radius = size / 2 - margin
        for i in range(n):
            start = 360.0 * i / n
            draw.pieslice(
                [c - radius, c - radius, c + radius, c + radius],
                start,
                start + 360.0 / n,
                fill=fg if i % 2 == 0 else ac,
            )
    elif family == "grid":
        n = 2 + param % 4
        step = (size - 2 * margin) / (n + 1)
        for i in range(1, n + 1):
            p = margin + step * i
            draw.line([(p, margin), (p, size - margin)], fill=fg, width=lw)
            draw.line([(margin, p), (size - margin, p)], fill=fg, width=lw)
        draw.rectangle([margin, margin, size - margin, size - margin], outline=ac, width=lw)
    elif family == "checker":
        n = 4 + 2 * (param % 3)
        step = (size - 2 * margin) / n
        for row in range(n):
            for col in range(n):
                if (row + col) % 2 == 0:
                    x0, y0 = margin + col * step, margin + row * step
                    draw.rectangle([x0, y0, x0 + step, y0 + step], fill=fg)
        draw.rectangle([margin, margin, size - margin, size - margin], outline=ac, width=lw)
    elif family == "diamond":
        n = 3 + param % 3
        for i in range(n, 0, -1):
            radius = (size / 2 - margin) * i / n
            points = [(c, c - radius), (c + radius, c), (c, c + radius), (c - radius, c)]
            draw.polygon(points, fill=fg if i % 2 else ac)
    elif family == "waves":
        n = 4 + param % 4
        amplitude = size / 24
        for i in range(n):
            base_y = margin + (size - 2 * margin) * (i + 0.5) / n
            points = []
            for x in range(margin, size - margin, 2):
                y = base_y + amplitude * math.sin(2 * math.pi * (x / size) * (2 + param % 3) + i)
                points.append((x, y))
            draw.line(points, fill=fg if i % 2 == 0 else ac, width=lw)
    elif family == "star":
        n = 5 + param % 4
        outer = size / 2 - margin
        inner = outer * (0.4 + 0.05 * (param % 3))
        points = []
        for i in range(2 * n):
            radius = outer if i % 2 == 0 else inner
            angle = math.pi * i / n - math.pi / 2
            points.append((c + radius * math.cos(angle), c + radius * math.sin(angle)))
        draw.polygon(points, fill=fg, outline=ac)
        draw.ellipse([c - outer, c - outer, c + outer, c + outer], outline=ac, width=lw)
    elif family == "cross":
        arm = size / (6 + param % 3)
        draw.rectangle([c - arm, margin, c + arm, size - margin], fill=fg)
        draw.rectangle([margin, c - arm, size - margin, c + arm], fill=fg)
        draw.rectangle([margin, margin, size - margin, size - margin], outline=ac, width=lw * 2)
        draw.rectangle(
            [margin * 2, margin * 2, size - margin * 2, size - margin * 2], outline=ac, width=lw
        )
    elif family == "lattice":
        spacing = size / (4 + param % 4)
        for offset in np.arange(-size, 2 * size, spacing):
            draw.line([(offset, 0), (offset + size, size)], fill=fg, width=lw)
            draw.line([(offset + size, 0), (offset, size)], fill=ac, width=lw)
        draw.rectangle([margin, margin, size - margin, size - margin], outline=fg, width=lw)
    elif family == "spiral":
        turns = 2 + param % 3
        points = []
        for theta in np.linspace(0, turns * 2 * math.pi, 400):
            radius = (size / 2 - margin) * theta / (turns * 2 * math.pi)
            points.append((c + radius * math.cos(theta), c + radius * math.sin(theta)))
        draw.line(points, fill=fg, width=lw * 2)
        draw.ellipse(
            [c - size / 6, c - size / 6, c + size / 6, c + size / 6], outline=ac, width=lw
        )
    elif family == "dots":
        n = 3 + param % 3
        step = (size - 2 * margin) / n
        radius = step * (0.22 + 0.04 * (param % 2))
        for row in range(n):
            for col in range(n):
                x = margin + step * (col + 0.5)
                y = margin + step * (row + 0.5)
                color = fg if (row + col) % 2 == 0 else ac
                draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=color)
        draw.rectangle([margin, margin, size - margin, size - margin], outline=fg, width=lw)
    elif family == "arches":
        n = 3 + param % 4
        for i in range(n, 0, -1):
            radius = (size / 2 - margin) * i / n
            draw.arc(
                [c - radius, c - radius, c + radius, c + radius],
                180,
                360,
                fill=fg if i % 2 else ac,
                width=lw * 2,
            )
        draw.line([(margin, c), (size - margin, c)], fill=fg, width=lw)
    else:  # pragma: no cover - 家族枚举受控
        raise ModelBuildError(f"未知合成图案家族: {family}")

    draw.rectangle([1, 1, size - 2, size - 2], outline=fg, width=lw)
    return image


def _add_noise(arr: np.ndarray, rng: np.random.Generator, sigma: float) -> np.ndarray:
    noise = rng.normal(0.0, sigma, arr.shape)
    return np.clip(arr.astype(np.float64) + noise, 0, 255).astype(np.uint8)


def _apply_variant(
    base: Image.Image,
    variant: str,
    rng: np.random.Generator,

) -> np.ndarray:
    size = base.size[0]
    if variant == "normal":
        return _add_noise(np.asarray(base), rng, 2.0)
    if variant == "rotated":
        angle = float(rng.uniform(-30.0, 30.0))
        rotated = base.rotate(
            angle, expand=False, resample=Image.BICUBIC, fillcolor=_BACKGROUND
        )
        return _add_noise(np.asarray(rotated), rng, 2.0)
    if variant == "perspective":
        src = np.float32([[0, 0], [size - 1, 0], [size - 1, size - 1], [0, size - 1]])
        jitter = rng.uniform(-0.08, 0.08, (4, 2)) * size
        dst = np.clip(src + jitter.astype(np.float32), 0, size - 1).astype(np.float32)
        matrix = cv2.getPerspectiveTransform(src, dst)
        warped = cv2.warpPerspective(
            np.asarray(base),
            matrix,
            (size, size),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=_BACKGROUND,
        )
        return _add_noise(warped, rng, 2.0)
    if variant == "blur_exposure":
        blurred = cv2.GaussianBlur(np.asarray(base), (5, 5), 1.2)
        if rng.random() < 0.5:
            exposed = blurred.astype(np.float64) * 1.35 + 20.0  # 过曝
        else:
            exposed = blurred.astype(np.float64) * 0.55 - 10.0  # 欠曝
        return _add_noise(np.clip(exposed, 0, 255).astype(np.uint8), rng, 1.5)
    if variant == "low_texture":
        blurred = cv2.GaussianBlur(np.asarray(base), (7, 7), 2.0)
        mean = blurred.reshape(-1, 3).mean(axis=0)
        flattened = blurred.astype(np.float64) * 0.15 + mean[None, None, :] * 0.85
        return _add_noise(np.clip(flattened, 0, 255).astype(np.uint8), rng, 1.0)
    raise ModelBuildError(f"未知合成变体: {variant}")


class SyntheticDatasetGenerator:
    """固定种子的合成数据集生成器；相同参数与种子可完整复现。"""

    def __init__(self, seed: int = 1234, image_size: int = 192) -> None:
        if image_size < 64:
            raise ModelBuildError("合成图像边长至少 64")
        self.seed = seed
        self.image_size = image_size

    def generation_params(self, **overrides: Any) -> dict[str, Any]:
        params = {"seed": self.seed, "image_size": self.image_size, "families": list(FAMILIES)}
        params.update(overrides)
        return params

    def generate(
        self,
        n_known_classes: int = 8,
        n_unknown_classes: int = 2,
        train_tiles: int = 3,
        validation_tiles: int = 1,
        test_tiles: int = 1,
    ) -> list[SampleRecord]:
        if n_known_classes < 2:
            raise ModelBuildError("已知类至少 2 个，否则候选间隔无意义")
        if n_known_classes + n_unknown_classes > len(FAMILIES):
            raise ModelBuildError("合成图案家族数量不足")
        if min(train_tiles, validation_tiles, test_tiles) < 1:
            raise ModelBuildError("各 split 实物数必须 >=1")
        samples: list[SampleRecord] = []
        tile_counter = 0
        class_specs = [
            (FAMILIES[i], False, train_tiles) for i in range(n_known_classes)
        ] + [
            (FAMILIES[n_known_classes + i], True, 0) for i in range(n_unknown_classes)
        ]
        for class_index, (family, is_unknown, n_train) in enumerate(class_specs):
            class_rng = np.random.default_rng([self.seed, class_index])
            fg = _PALETTE[class_index % len(_PALETTE)]
            ac = _PALETTE[(class_index + 3) % len(_PALETTE)]
            param = int(class_rng.integers(0, 7))
            pattern_id = f"syn-unknown-{family}" if is_unknown else f"syn-{family}"
            split_plan: list[tuple[str, int, tuple[str, ...]]] = []
            if not is_unknown:
                split_plan.append(("train", n_train, TRAIN_VARIANTS))
            split_plan.append(("validation", validation_tiles, VALIDATION_VARIANTS))
            split_plan.append(("test", test_tiles, TEST_VARIANTS))
            for split, n_tiles, variants in split_plan:
                for tile_index in range(n_tiles):
                    tile_counter += 1
                    tile_rng = np.random.default_rng([self.seed, class_index, tile_counter])
                    tile_fg = _jitter_color(fg, tile_rng)
                    tile_ac = _jitter_color(ac, tile_rng)
                    tile_param = param + int(tile_rng.integers(0, 2))
                    base = _render_base(family, self.image_size, tile_fg, tile_ac, tile_param)
                    tile_id = f"phys-{pattern_id}-{split}-{tile_index:02d}"
                    for variant_index, variant in enumerate(variants):
                        capture_rng = np.random.default_rng(
                            [self.seed, tile_counter, variant_index]
                        )
                        rgb = _apply_variant(base, variant, capture_rng)
                        batch_id = f"batch-{tile_id}-{variant}-{variant_index:02d}"
                        sample_id = f"{tile_id}-{variant}-{variant_index:02d}"
                        digest = hashlib.sha256()
                        digest.update(rgb.tobytes(order="C"))
                        samples.append(
                            SampleRecord(
                                sample_id=sample_id,
                                pattern_id=pattern_id,
                                physical_tile_id=tile_id,
                                capture_batch_id=batch_id,
                                split=split,
                                variant=variant,
                                data_origin="synthetic",
                                sha256=digest.hexdigest(),
                                is_unknown=is_unknown,
                                image=rgb,
                            )
                        )
        return samples