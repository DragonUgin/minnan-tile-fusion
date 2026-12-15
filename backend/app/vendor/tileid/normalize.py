# -*- coding: utf-8 -*-
"""几何归一化：去边框 / 小角度矫正 / 非方补方 / 局部窗口。

设计原则（每条都有实测依据，见 `docs/归一化与配色改进_20261121.md`）

1. **只修"拍摄几何"，不动纹样**。每一步都要过"证据门槛"才算数。
2. **宁少切不错切**：错误裁切会让结构分永久性变差，漏切只是维持现状。
3. **全部只作用在查询侧**，库侧模板保持原样，避免"库改了、索引没重建"。
4. 每个判据都有**反例测试**：干净库图误切率、合成框的命中率、角度估计误差。

对外只暴露 `preprocess(im) -> (im2, info)`，`info` 记录做了什么，
上层会把归一化动作写进返回理由（可解释性）。
"""
from __future__ import annotations

import numpy as np
from PIL import Image

# ---------------- 门槛（都由验证脚本定过，改动请重跑 tools/regress.py）
FRAME_MIN_TRIM = 0.020     # 小于 2% 不值得切
FRAME_MAX_TRIM = 0.240     # 单边最多 24%
FRAME_BAND_RATIO = 0.62    # 外带的平均结构能量必须低于全图中位的这个比例
SKEW_MIN_DEG = 1.2
SKEW_MAX_DEG = 14.0
SKEW_MIN_COHERENCE = 0.055 # 方向直方图峰值占比，低于此值认为没有主方向


def _gray(im: Image.Image, size: int) -> np.ndarray:
    return np.asarray(im.convert("L").resize((size, size), Image.BILINEAR), np.float32) / 255.0


def _highpass(im: Image.Image, size: int = 224, div: int = 8) -> np.ndarray:
    """低频展平：原图减去"缩到 1/div 再放大"的版本。

    不用卷积核自己实现——第一版用积分图做 box filter，边界处理写错，
    导致剖面全是噪声、边框检测永不触发。这里直接复用 PIL 的重采样，
    与 `core.fingerprint()` 走同一套假设，避免两处不一致。
    """
    g = im.convert("L").resize((size, size), Image.BILINEAR)
    s = max(4, size // div)
    low = g.resize((s, s), Image.BILINEAR).resize((size, size), Image.BILINEAR)
    return np.asarray(g, np.float32) / 255.0 - np.asarray(low, np.float32) / 255.0


def _side_trim(h: np.ndarray, axis: int, max_trim: float) -> float:
    """一条边上"平坦带"的宽度（比例）。

    判据：从这条边往里走，累积平均结构能量保持低位的最远处即为框内缘。
      · 外框是**平坦的**（低结构能量），纹样区不是 —— 这是判别主依据
      · 没有平坦带就返回 0（干净图不会被切）
    比"找最强的边"稳：第一版用峰值拾取，在合成框上把 10% 判成 17.9%，
    因为它找到了纹样自己的强边。
    """
    n = h.shape[axis]
    lim = int(n * max_trim)
    lo = max(2, int(n * FRAME_MIN_TRIM))
    if lim <= lo + 2:
        return 0.0
    prof = h.mean(axis=1 - axis)                 # 沿垂直方向平均 → 每条线的能量
    ref = float(prof.mean()) + 1e-6
    best = 0.0
    for p in range(lim, lo, -1):
        band = prof[:p] if axis == 1 else prof[n - p:]
        if float(band.mean()) <= FRAME_BAND_RATIO * ref:
            best = p / n
            break
    return best


def detect_frame(im: Image.Image, size: int = 224):
    """返回四条边各自要切掉的**比例** [left, top, right, bottom]。"""
    h = np.abs(_highpass(im, size))
    left = _side_trim(h, 1, FRAME_MAX_TRIM)            # axis=1: 沿列方向
    right = _side_trim(h[:, ::-1], 1, FRAME_MAX_TRIM)
    top = _side_trim(h, 0, FRAME_MAX_TRIM)
    bottom = _side_trim(h[::-1, :], 0, FRAME_MAX_TRIM)
    return [left, top, right, bottom]


def trim_frame(im: Image.Image):
    fl, ft, fr, fb = detect_frame(im)
    if max(fl, ft, fr, fb) < FRAME_MIN_TRIM:
        return im, None
    w, h = im.size
    box = (int(fl * w), int(ft * h), int(w - fr * w), int(h - fb * h))
    if box[2] - box[0] < w * 0.45 or box[3] - box[1] < h * 0.45:
        return im, None
    return im.crop(box), {"trim": [round(x, 3) for x in (fl, ft, fr, fb)]}


def _orient_hist(g: np.ndarray, bins: int = 180):
    gy, gx = np.gradient(g)
    mag = np.hypot(gx, gy)
    ang = (np.degrees(np.arctan2(gy, gx)) % 90.0)      # 折到 [0,90)
    hist, _ = np.histogram(ang, bins=bins, range=(0, 90), weights=mag)
    return hist


def estimate_skew(im: Image.Image, size: int = 192) -> tuple[float, float]:
    """梯度方向直方图估主方向。返回 (需要矫正的角度°, 相干度)。

    为什么不用结构张量：在高通图上张量解算会把角度翻倍且在近对角时跳变，
    实测旋转 5° 的图估出 -14.8°/-72.9°/85.6° 三个互相矛盾的值。
    方向直方图直接取众数，稳定得多。
    """
    g = _highpass(im, size, div=8)
    hist = _orient_hist(g)
    # 环形平滑，避免众数落在 bin 边界
    k = np.array([1, 2, 3, 2, 1], np.float64); k /= k.sum()
    sm = np.convolve(np.r_[hist[-2:], hist, hist[:2]], k, mode="same")[2:-2]
    i = int(np.argmax(sm))
    peak = np.degrees((i + 0.5) / len(hist) * 90.0)
    coh = float(sm[i] / (sm.sum() + 1e-9))
    ang = peak if peak <= 45.0 else peak - 90.0
    return float(ang), coh


def deskew(im: Image.Image, max_pass: int = 2):
    """⚠️ 实验性，默认**不启用**。

    内容里不一定有长直边：干净的设计砖（纹样居中、无砖缝）梯度方向是散的，
    方向直方图峰占比只有 0.02–0.03，估出来的角度是纹样自己的主方向，不是构图。
    实测：对库图做 ±3/5/8° 旋转，估计误差 6–22°，比不矫正更差。

    结论：**小角度不该"估"，该"搜"**。见 `core.StructureIndex.search_multi`
    配合 `angle_variants()`，把 ±N 度当假设枚举，由得分决定。
    """
    total = 0.0
    for _ in range(max_pass):
        ang, coh = estimate_skew(im)
        if coh < SKEW_MIN_COHERENCE or abs(ang) < SKEW_MIN_DEG or abs(ang) > SKEW_MAX_DEG:
            break
        im = im.rotate(-ang, resample=Image.BICUBIC, expand=False)
        total += ang
    if abs(total) < SKEW_MIN_DEG:
        return im, None
    return im, {"deskew": round(total, 2)}


def pad_square(im: Image.Image, tol: float = 0.04):
    """非方图补成方形：**边缘复制**，不补黑边。

    实测教训（来自实施记录）：补黑边等于在四周加一圈强边缘，
    归一化互相关会被它主导，裁边 8% 的图 top1 从 86.7% 掉到 30%。
    """
    w, h = im.size
    if abs(w / h - 1.0) <= tol:
        return im, None
    m = max(w, h)
    a = np.asarray(im.convert("RGB"))
    dy, dx = m - h, m - w
    t, l = dy // 2, dx // 2
    out = np.pad(a, ((t, dy - t), (l, dx - l), (0, 0)), mode="edge")
    return Image.fromarray(out), {"pad": [w, h]}


def preprocess(im: Image.Image, trim: bool = True, square: bool = True):
    """查询侧几何归一化（不做角度估计，理由见 `deskew()` 的说明）。

    返回 (新图, 记录)。注意：这是"单假设"版本，用于出图和可解释展示；
    **检索路径请用 `variants()`**，它保留原样假设，误切不会赢。
    """
    info = {}
    im0 = im
    if trim:
        im, i1 = trim_frame(im)
        if i1:
            info.update(i1)
    if square:
        im, i3 = pad_square(im)
        if i3:
            info.update(i3)
    info["changed"] = im is not im0
    return im, info


def angle_variants(im: Image.Image, degs=(-4.0, 0.0, 4.0)):
    """小角度假设：返回 [(标签, 图)]。用于"搜"而不是"估"。"""
    out = [("0deg", im)]
    for d in degs:
        if abs(d) < 0.1:
            continue
        out.append(("%+gdeg" % d, im.rotate(-d, resample=Image.BICUBIC, expand=False)))
    return out


def square_variants(im: Image.Image, tol: float = 0.04):
    """非方图的两种处理假设：补方（保内容）+ 居中裁方（保比例）。

    为什么两个都要：实测把方砖压成 1.5:1 后，只补方得 0.20、只裁方得 0.31，
    都不好——因为没有一种处理能"猜回"原本的长宽比。既然猜不出，就都当假设，
    让结构分选。方形图直接原样返回。
    """
    w, h = im.size
    if abs(w / h - 1.0) <= tol:
        return [("asis", im)]
    out = [("asis", im)]
    p, info = pad_square(im)
    if info:
        out.append(("pad", p))
    m = min(w, h)
    out.append(("crop", im.crop(((w - m) // 2, (h - m) // 2,
                                 (w + m) // 2, (h + m) // 2))))
    return out


def variants(im: Image.Image, trim: bool = True, square: bool = True,
             angles=None, windows=None):
    """生成检索用的指纹假设集合 [(标签, 图)]。

    顺序即优先级：原样 → 补方/裁方 → 切框 → 角度 → 局部窗口。
    原样永远排第一，所以任何一个"处理过头"的假设都不可能把对的答案挤掉。
    """
    base = square_variants(im) if square else [("asis", im)]

    out = list(base)
    if trim:
        for tag, v in base:
            t, i1 = trim_frame(v)
            if i1:
                out.append(("trim:" + tag, t))
    if angles:
        out.extend(angle_variants(base[0][1], angles))
    if windows:
        for j, w in enumerate(crop_windows(base[0][1], windows)):
            out.append(("win%d" % j, w))
    return out


# ---------------------------------------------------------------- 局部窗口
def window_boxes(frac: float = 0.74):
    """中心 + 四角，共 5 个窗口（比例坐标）。

    为什么需要：整图对整图在"查询只是参考的一部分"时必然失败
    （实测：只截中央 70% 时 top1 从 0.865 掉到 0.073）。
    """
    m = (1.0 - frac) / 2.0
    b = [(m, m, m + frac, m + frac)]
    for y in (0.0, 1.0 - frac):
        for x in (0.0, 1.0 - frac):
            b.append((x, y, x + frac, y + frac))
    return b


def crop_windows(im: Image.Image, boxes=None):
    w, h = im.size
    if boxes is None:
        boxes = window_boxes()
    return [im.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
            for x0, y0, x1, y1 in boxes]
