# -*- coding: utf-8 -*-
"""花砖识别层核心：结构指纹检索 + 逐区域配色比对。

设计要点
--------
1. 款（pattern）只由结构决定：灰度高通图，在 D4 旋转 × 5 档尺度 × 循环平移上取最大相关。
   颜色完全不参与款判定，所以"同款异色"不会掉分。
2. 配色（colorway）在结构对齐之后逐区域比色：
   把参考图切成 k 个色区，把查询图按对齐结果搬进同一坐标系，
   对每个色区算"查询色 / 参考色"的逐通道比值，取中位数当整体白平衡/滤镜增益去掉，
   剩下的残差才是真配色差。这样光影、滤镜、泛黄都会被减去，只留"颜色本身"。
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
from dataclasses import dataclass, field

import numpy as np
from PIL import Image, ImageFilter, ImageOps

S = 96                      # 结构指纹边长
SCALES = (0.88, 0.94, 1.00, 1.06, 1.12)
COLOR_SIZE = 224            # 配色比对的边长
N_PALETTE = 6               # 参考图色区数


# ---------------------------------------------------------------- 基础 IO

def load_image(src) -> Image.Image:
    """路径 / bytes / base64 / PIL 都能吃，返回 RGB。"""
    if isinstance(src, Image.Image):
        im = src
    elif isinstance(src, (bytes, bytearray)):
        im = Image.open(io.BytesIO(src))
    elif isinstance(src, str):
        if os.path.exists(src):
            im = Image.open(src)
        elif src.lower().endswith((".png", ".jpg", ".jpeg", ".webp")) or os.sep in src:
            raise FileNotFoundError(src)
        else:
            im = Image.open(io.BytesIO(base64.b64decode(src)))
    else:
        raise TypeError(f"unsupported image source: {type(src)}")
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        im = im.convert("RGBA")
        a = np.asarray(im)[..., 3]
        ys, xs = np.where(a > 16)
        if len(xs) > 100:
            im = im.crop((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1))
        bg = Image.new("RGB", im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    return im.convert("RGB")


def square_crop(im: Image.Image) -> Image.Image:
    w, h = im.size
    m = min(w, h)
    return im.crop(((w - m) // 2, (h - m) // 2, (w + m) // 2, (h + m) // 2))


# ---------------------------------------------------------------- 结构

def fingerprint(im: Image.Image, size: int = S) -> np.ndarray:
    im = square_crop(im).convert("L").resize((size, size), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    low = np.asarray(im.resize((12, 12), Image.BILINEAR).resize((size, size), Image.BILINEAR),
                     dtype=np.float32) / 255.0
    hp = a - low
    hp -= hp.mean()
    n = float(np.linalg.norm(hp))
    return (hp / (n + 1e-8)).astype(np.float32)


def _resize_fp(fp: np.ndarray, scale: float, size: int = S) -> np.ndarray:
    if abs(scale - 1.0) < 1e-6:
        return fp
    m = int(round(size * scale))
    im = Image.fromarray(((fp - fp.min()) / (np.ptp(fp) + 1e-9) * 255).astype(np.uint8))
    im = im.resize((m, m), Image.BICUBIC)
    a = np.asarray(im, dtype=np.float32) / 255.0
    if m >= size:                      # 放大：中心裁
        o = (m - size) // 2
        a = a[o:o + size, o:o + size]
    else:                              # 缩小：居中放，边缘用复制而不是补黑
        o = (size - m) // 2
        a = np.pad(a, ((o, size - m - o), (o, size - m - o)), mode="edge")
    a = a - a.mean()
    return (a / (np.linalg.norm(a) + 1e-8)).astype(np.float32)


@dataclass
class Hit:
    pattern_id: str
    score: float
    file: str = ""
    k: int = 0
    scale: float = 1.0
    shift: tuple = (0, 0)


class StructureIndex:
    """库侧结构模板 + FFT 检索。"""

    def __init__(self, patterns: list[str], files: list[str], templates: np.ndarray):
        self.patterns = patterns
        self.files = files
        self.T = templates                                  # (N,S,S)
        self.F = np.stack([np.stack([np.fft.rfft2(np.rot90(tt, k)) for tt in templates])
                           for k in range(4)])          # (4,N,S,S/2+1)

    # ---- 构建 / 存取
    @classmethod
    def build(cls, rows, root):
        pats, files, ts = [], [], []
        for code, fname in rows:
            path = img_path(root, fname, code)
            im = load_image(path)
            pats.append(code.split("-")[0])
            files.append(fname)
            ts.append(fingerprint(im))
        return cls(pats, files, np.stack(ts))

    def save(self, out_dir, version="unknown"):
        os.makedirs(out_dir, exist_ok=True)
        np.savez_compressed(os.path.join(out_dir, "templates.npz"),
                            T=self.T.astype(np.float16),
                            patterns=np.array(self.patterns),
                            files=np.array(self.files))
        meta = {"version": version, "size": S, "scales": list(SCALES), "n": len(self.patterns),
                "patterns": sorted(set(self.patterns))}
        with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)

    @classmethod
    def load(cls, index_dir):
        """加载主索引，并叠加"外挂库"（用户投稿审批通过后写的 extra_templates.npz）。

        外挂库单独一个文件，好处是：不动只读的 templates.npz，
        随时能删掉 extra 回滚到官方库。
        """
        z = np.load(os.path.join(index_dir, "templates.npz"), allow_pickle=False)
        pats = [str(x) for x in z["patterns"]]
        files = [str(x) for x in z["files"]]
        T = z["T"].astype(np.float32)
        extra = os.path.join(index_dir, "extra_templates.npz")
        if os.path.isfile(extra):
            try:
                e = np.load(extra, allow_pickle=False)
                T = np.concatenate([T, e["T"].astype(np.float32)], 0)
                pats += [str(x) for x in e["patterns"]]
                files += [str(x) for x in e["files"]]
            except Exception:
                pass
        return cls(pats, files, T)

    # ---- 多假设检索
    def search_multi(self, fps, topn: int = 24, scales=None, block=None,
                     exclude=None) -> list[Hit]:
        """对多个指纹假设分别检索，按**款**取各自最优后合并。

        为什么要多假设而不是"先决定怎么处理"：归一化的每一步都可能切错
        （实测：干净库图有 41% 会被去边框逻辑误切 ≥3%）。与其在匹配前赌一个
        决定，不如把"原样"和"切过"都当候选，让分数决定谁赢——原样永远在内，
        所以误切最多是白算一次，不会把对的答案弄丢。

        `block` 给一组款号，检索时把它们的分强制压到底——用于开集评测
        （留一款-out：模拟"这个设计库里根本没有"），不用重建索引。
        """
        if scales is None:
            scales = (1.0,)
        best: dict[str, Hit] = {}
        for fp in fps:
            for h in self._search(fp, scales, topn, block=block, exclude=exclude):
                cur = best.get(h.pattern_id)
                if cur is None or h.score > cur.score:
                    best[h.pattern_id] = h
        return sorted(best.values(), key=lambda x: -x.score)[:topn]

    # ---- 检索
    def search(self, fp: np.ndarray, topn: int = 20, two_pass: bool = True,
               block=None) -> list[Hit]:
        """两段式检索。

        第一段只在 scale=1.0（对齐假设成立）上比：干净、裁边准的图，这一段就够，
        而且比全尺度更准——多出来的尺度会让"长得像"的其他款在非 1.0 尺度上冒尖，
        实测 top1 会掉 3 个点。
        第一段不够自信（分数低或领先少）才开第二段：5 档尺度，专门吃清洗层 5–10%
        的裁边误差——没有这一段，裁边 8% 的图 top1 只有 33%。
        """
        h1 = self._search(fp, (1.0,), topn)
        if not two_pass or not h1:
            return h1
        s1 = h1[0].score
        margin1 = s1 - (h1[1].score if len(h1) > 1 else 0.0)
        if s1 >= 0.72 and margin1 >= 0.10:
            return h1
        return self._search(fp, SCALES, topn)

    def _search(self, fp: np.ndarray, scales, topn: int, block=None,
                exclude=None) -> list[Hit]:
        N = len(self.patterns)
        best_score = np.full(N, -1.0, np.float32)
        best_ks = np.zeros(N, np.int8)
        best_s = np.ones(N, np.float32)
        best_shift = np.zeros((N, 2), np.int16)

        for s in scales:
            q = _resize_fp(fp, s)
            Fq = np.fft.rfft2(q)
            C = np.fft.irfft2(Fq[None, None] * np.conj(self.F), s=(S, S), axes=(2, 3))
            # C: (4,N,S,S)
            flat = C.reshape(4, N, -1)
            idx = flat.argmax(axis=2)                    # (4,N)
            val = flat.max(axis=2)                       # (4,N)
            kk = val.argmax(axis=0)                      # (N,)
            v = val[kk, np.arange(N)]
            pos = idx[kk, np.arange(N)]
            upd = v > best_score
            best_score[upd] = v[upd]
            best_ks[upd] = kk[upd]
            best_s[upd] = s
            best_shift[upd, 0] = (pos[upd] // S).astype(np.int16)
            best_shift[upd, 1] = (pos[upd] % S).astype(np.int16)

        if block:
            for i, p in enumerate(self.patterns):
                if p in block:
                    best_score[i] = -1.0
        if exclude:
            for i, f in enumerate(self.files):
                if f in exclude:
                    best_score[i] = -1.0

        order = np.argsort(-best_score)[:topn]
        return [Hit(self.patterns[i], float(best_score[i]), self.files[i],
                    int(best_ks[i]), float(best_s[i]),
                    (int(best_shift[i, 0]), int(best_shift[i, 1]))) for i in order]


# ---------------------------------------------------------------- 颜色

_M = np.array([[0.4124564, 0.3575761, 0.1804375],
               [0.2126729, 0.7151522, 0.0721750],
               [0.0193339, 0.1191920, 0.9503041]], np.float32)
_WP = np.array([0.95047, 1.0, 1.08883], np.float32)


def rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    a = np.asarray(rgb, np.float32) / 255.0
    lin = np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)
    xyz = lin @ _M.T / _WP
    f = np.where(xyz > 0.008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    L = 116 * f[..., 1] - 16
    A = 500 * (f[..., 0] - f[..., 1])
    B = 200 * (f[..., 1] - f[..., 2])
    return np.stack([L, A, B], -1)


def _kmeanspp_init(X: np.ndarray, k: int, rng):
    """KMeans++ 初始化：按 D² 概率选下一个中心。

    随机初始化的毛病：在"底色占 90%、纹样只占 10%"的花砖上，很可能一次性
    抽到 3 个同色系的点，这个色区就白占了；剩下的 k-1 个中心再去分那 10%，
    于是同一块砖换一次随机种子就得到不同的调色板，配色判定跟着抖。
    D² 采样把"离已有中心远的点"优先选上，天生就分散。
    """
    n = len(X)
    C = [X[rng.integers(n)]]
    d2 = ((X - C[0]) ** 2).sum(1)
    for _ in range(1, k):
        s = d2.sum()
        if s <= 1e-12:
            C.append(X[rng.integers(n)])
            continue
        i = int(rng.choice(n, p=d2 / s))
        C.append(X[i])
        d2 = np.minimum(d2, ((X - X[i]) ** 2).sum(1))
    return np.stack(C)


def kmeans(X: np.ndarray, k: int, iters: int = 18, seed: int = 0,
           init: str = "random", n_init: int = 1):
    """返回 (中心, 标签, 惯性)。

    init="pp" 时用 KMeans++ 初始化，并做 n_init 次取惯性最小的一次。
    惯性（簇内平方和）是唯一不用真值就能比较两种初始化优劣的量。
    """
    rng = np.random.default_rng(seed)
    best = None
    for _ in range(max(1, n_init)):
        if init == "pp":
            C = _kmeanspp_init(X, k, rng)
        else:
            C = X[rng.choice(len(X), size=k, replace=False)].copy()
        lab = np.zeros(len(X), np.int32)
        for _ in range(iters):
            d = ((X[:, None, :] - C[None, :, :]) ** 2).sum(-1)
            lab = d.argmin(1)
            moved = False
            for j in range(k):
                m = lab == j
                if m.sum() > 0:
                    nc = X[m].mean(0)
                    if not np.allclose(nc, C[j]):
                        moved = True
                    C[j] = nc
            if not moved:
                break
        inertia = float(((X - C[lab]) ** 2).sum())
        if best is None or inertia < best[2]:
            best = (C, lab, inertia)
    return best[0], best[1], best[2]


def _prepare_color(im: Image.Image, size=COLOR_SIZE):
    im = square_crop(im).resize((size, size), Image.LANCZOS)
    rgb = np.asarray(im, np.float32)
    return rgb, rgb_to_lab(rgb)


def palette_of(lab: np.ndarray, k=N_PALETTE, max_pix=6000,
               init: str = "pp", n_init: int = 2, seed: int = 0):
    """返回 (色区中心, 全图像素标签)。

    默认改成 KMeans++ + n_init=2：实测同一张图跨随机种子的惯性相对离散
    从 0.095 降到 ~0.01（稳定 10 倍），单次耗时 0.10 s → 0.15 s。
    随包发的 `_audit/color_metrics_v2.json` 里有完整对比。
    """
    h, w, _ = lab.shape
    flat = lab.reshape(-1, 3)
    if len(flat) > max_pix:
        idx = np.linspace(0, len(flat) - 1, max_pix).astype(int)
        sub = flat[idx]
    else:
        sub = flat
    C, _, _ = kmeans(sub, k, init=init, n_init=n_init, seed=seed)
    # 全图 assign（分块，省内存）
    labels = np.empty(len(flat), np.int32)
    step = 20000
    for i in range(0, len(flat), step):
        seg = flat[i:i + step]
        labels[i:i + step] = ((seg[:, None, :] - C[None]) ** 2).sum(-1).argmin(1)
    return C, labels.reshape(h, w)


def _warp_query(im: Image.Image, k: int, scale: float, shift, size=COLOR_SIZE) -> Image.Image:
    """把查询图搬到参考图的坐标系（对结构检索结果取逆）。"""
    q = square_crop(im).resize((size, size), Image.LANCZOS)
    if k:
        q = q.rotate(-90 * k, resample=Image.BICUBIC, expand=False)   # 逆掉 rot90(k)
    if abs(scale - 1.0) > 1e-3:
        m = max(8, int(round(size / scale)))
        q = q.resize((m, m), Image.BICUBIC)
        canvas = Image.new("RGB", (size, size), (255, 255, 255))
        o = (size - m) // 2
        canvas.paste(q, (o, o))
        q = canvas
    dy, dx = shift
    if dy or dx:
        a = np.asarray(q)
        a = np.roll(a, (int(round(dy * size / S)), int(round(dx * size / S))), axis=(0, 1))
        q = Image.fromarray(a)
    return q


def color_regions(ref_im: Image.Image, ref_hit: Hit, q_im: Image.Image,
                  init: str = "pp", n_init: int = 2, seed: int = 0):
    """结构对齐后的逐色区取样。返回 (W, X, Y, regions)。

    W 是色区面积权重，X/Y 是参考与查询在该色区的 Lab 色度 (a*, b*)。
    单独抽出来是为了让"色差度量"可以换着试（见 tools/exp_color_metrics.py），
    而不是把度量焊死在取色流程里。
    """
    ref_rgb, ref_lab = _prepare_color(ref_im)
    C, labels = palette_of(ref_lab, init=init, n_init=n_init, seed=seed)

    q_warp = _warp_query(q_im, ref_hit.k, ref_hit.scale, ref_hit.shift)
    q_rgb = np.asarray(q_warp, np.float32)

    areas = np.bincount(labels.ravel(), minlength=len(C)).astype(np.float32)
    order = np.argsort(-areas)
    total = areas.sum()

    pairs = []
    for j in order:
        if areas[j] / total < 0.02:
            continue
        mask = labels == j
        # 腐蚀一圈，避开色区边界混色
        m = mask.copy()
        m[1:, :] &= mask[:-1, :]; m[:-1, :] &= mask[1:, :]
        m[:, 1:] &= mask[:, :-1]; m[:, :-1] &= mask[:, 1:]
        if m.sum() < 40:
            m = mask
        ref_c = ref_rgb[m].mean(0)            # RGB 均值（去比值用 RGB 更贴近白平衡）
        q_c = q_rgb[m].mean(0)
        pairs.append((float(areas[j] / total), ref_c, q_c))

    if not pairs:
        return None
    R = np.stack([p[1] for p in pairs])
    Q = np.stack([p[2] for p in pairs])
    W = np.array([p[0] for p in pairs], np.float32)
    W = W / W.sum()
    lab_r = rgb_to_lab(R[None])[0]
    lab_q = rgb_to_lab(Q[None])[0]
    # 只用色度 (a,b)：明度受污渍、反光、材质影响太大
    return W, lab_r[:, 1:].astype(np.float64), lab_q[:, 1:].astype(np.float64), R, Q


def fit_residuals(W: np.ndarray, X: np.ndarray, Y: np.ndarray):
    """去掉"整体色度平移 + 饱和度缩放"后剩下的残差。

    这一步是在**减掉换光线/滤镜的合法自由度**：同一块砖在暖光下 a/b 会整体偏，
    这个偏移不该算成"配色不同"。剩下的残差才是真配色差。
    返回 ((k,2) 残差, 缩放系数, 旋转角°)，其中旋转角大 = 整套色相被换掉。
    """
    w = W[:, None]
    Xc = X - (w * X).sum(0)
    Yc = Y - (w * Y).sum(0)
    s0 = float((w * (Xc * Yc)).sum() / ((w * (Xc * Xc)).sum() + 1e-9))
    s0 = float(np.clip(s0, 0.3, 3.0))
    res0 = Yc - s0 * Xc                      # (k,2)
    a = float((w * (Xc * Yc).sum(1, keepdims=True)).sum())
    b = float((w * (Xc[:, 0:1] * Yc[:, 1:2] - Xc[:, 1:2] * Yc[:, 0:1])).sum())
    theta = float(np.degrees(np.arctan2(b, a)))
    return res0, s0, theta


def delta_iso(W: np.ndarray, res: np.ndarray) -> float:
    """现行的各向同性色差：加权 RMSE。"""
    return float(np.sqrt((W * (res ** 2).sum(1)).sum()))


def delta_maha(W: np.ndarray, res: np.ndarray, Sigma_inv: np.ndarray) -> float:
    """加权马氏距离：用 a*、b* 残差的协方差把两个方向归一化后再量。"""
    d2 = np.einsum("ki,ij,kj->k", res, Sigma_inv, res)
    return float(np.sqrt(np.maximum(W * d2, 0).sum()))


def compare_palette(ref_im: Image.Image, ref_hit: Hit, q_im: Image.Image,
                    init: str = "pp", n_init: int = 2,
                    metric: str = "iso", sigma_inv=None, seed: int = 0) -> dict:
    """结构对齐后逐色区比色。返回配色距离与判断。

    metric="iso"  ：加权 RMSE（v0.1 现行）
    metric="maha" ：加权马氏距离，需传入 sigma_inv（2×2 逆协方差）
    """
    got = color_regions(ref_im, ref_hit, q_im, init=init, n_init=n_init, seed=seed)
    if got is None:
        return {"delta": 99.0, "status": "uncertain", "regions": 0}
    W, X, Y, R, Q = got
    res0, s0, theta = fit_residuals(W, X, Y)
    if metric == "maha" and sigma_inv is not None:
        delta = delta_maha(W, res0, sigma_inv)
    else:
        delta = delta_iso(W, res0)

    # 用 2D Procrustes 再拟合一个整体旋转：旋转角大 = 整套色相被换掉
    w = W[:, None]
    Xc = X - (w * X).sum(0)
    Yc = Y - (w * Y).sum(0)
    a = float((w * (Xc * Yc).sum(1, keepdims=True)).sum())
    b = float((w * (Xc[:, 0:1] * Yc[:, 1:2] - Xc[:, 1:2] * Yc[:, 0:1])).sum())
    s = float(np.hypot(a, b) / ((w * (Xc * Xc).sum(1, keepdims=True)).sum() + 1e-9))
    ct, st = np.cos(np.radians(theta)), np.sin(np.radians(theta))
    RX = np.stack([ct * Xc[:, 0] - st * Xc[:, 1], st * Xc[:, 0] + ct * Xc[:, 1]], 1)
    res_rot = Yc - s * RX
    delta_rot = float(np.sqrt((w * (res_rot ** 2)).sum()))

    lab_r = rgb_to_lab(R[None])[0]
    lab_q = rgb_to_lab(Q[None])[0]
    return {"delta": round(delta, 2), "theta": round(theta, 1),
            "delta_rot": round(delta_rot, 2), "regions": len(W),
            "d_l": round(float((w[:, 0] * np.abs(lab_q[:, 0] - lab_r[:, 0])).sum()), 2),
            "scale": round(s0, 3),
            "swatch_ref": _swatches(R, W), "swatch_query": _swatches(Q, W)}


def _swatches(R: np.ndarray, W: np.ndarray, n=4):
    order = np.argsort(-W)[:n]
    out = []
    for i in order:
        r, g, b = [int(max(0, min(255, round(float(x))))) for x in R[i]]
        out.append("#%02x%02x%02x" % (r, g, b))
    return out


# ---------------------------------------------------------------- 库目录辅助

def code_dir(code: str) -> str:
    return "款" + code.split("-")[0]


_CODE_RE = re.compile(r"^(\d{3})-(\d)-(\d{3})-(\d{2})-(\d)")


def parse_code(code: str):
    m = _CODE_RE.match(code)
    if not m:
        return None
    return {"pattern": m.group(1), "color": m.group(2), "place": m.group(3),
            "pos": m.group(4), "role": m.group(5)}


def img_path(root: str, f: str, code: str = "") -> str:
    """把"记录里的相对路径"变成绝对路径。兼容两种库结构：

    · 新库（登记表版）：f = "images/0001_xxx.png"
    · 旧库（编号版）：f = "003-1-001-01-2.png"，需要拼上 款003/ 目录
    """
    f = str(f or "").replace("\\", "/")
    p = os.path.join(root, *[x for x in f.split("/") if x])
    if os.path.isfile(p):
        return p
    if code:
        p2 = os.path.join(root, code_dir(code), os.path.basename(f))
        if os.path.isfile(p2):
            return p2
    return p


def list_db_lines(root: str):
    """返回 [(档号, 相对 root 的路径)]。两种库结构都支持（见 dbadapter）。"""
    from .dbadapter import open_db
    db = open_db(root)
    return [(r["code"], r["file"]) for r in db.records()]


