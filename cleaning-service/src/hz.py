#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""hz.py - geometry / overlay / warp utilities for the hua-zhuan cleaning layer.

Only numpy + Pillow.  Output is deterministic for the same input and params.

Subcommands
-----------
info    <img>                         image size + exif orientation
grid    <img> --out png [--step 240]  labelled coordinate grid overlay (for VLM reading)
overlay <img> --spec json --out png   draw points / lines / quads / labels
warp    <img> --quad ... --out png    homography rectification of one brick
metrics <img> [--expect-ratio 1.0]    basic spec metrics
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from typing import Iterable, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

import cutmetrics as CM

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff"}


# --------------------------------------------------------------------------
# io
# --------------------------------------------------------------------------
def load_rgb(path: str) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
        img = Image.alpha_composite(bg, img)
    return img.convert("RGB")


def font(size: int) -> ImageFont.ImageFont:
    for name in ("arialbd.ttf", "arial.ttf", "segoeuib.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def bilinear(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    h, w = arr.shape[:2]
    x = np.clip(xs, 0, w - 1.001)
    y = np.clip(ys, 0, h - 1.001)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    return (arr[y0, x0] * (1 - fx) * (1 - fy) + arr[y0, x0 + 1] * fx * (1 - fy)
            + arr[y0 + 1, x0] * (1 - fx) * fy + arr[y0 + 1, x0 + 1] * fx * fy)


def preview(img: Image.Image, out: str, max_side: int = 1400) -> str:
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    im.save(out, quality=92)
    return out


# --------------------------------------------------------------------------
# homography
# --------------------------------------------------------------------------
def homography(src: Sequence[Sequence[float]], dst: Sequence[Sequence[float]]) -> np.ndarray:
    """DLT: 3x3 H mapping src -> dst (h33 = 1)."""
    A = []
    for (x, y), (u, v) in zip(src, dst):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    A = np.asarray(A, dtype=np.float64)
    _, _, vt = np.linalg.svd(A)
    H = vt[-1].reshape(3, 3)
    return H / H[2, 2]


def apply_h(H: np.ndarray, pts: np.ndarray) -> np.ndarray:
    pts = np.asarray(pts, dtype=np.float64)
    ones = np.ones((pts.shape[0], 1))
    q = np.hstack([pts, ones]) @ H.T
    return q[:, :2] / q[:, 2:3]


def quad_side_stats(quad: np.ndarray) -> dict:
    q = np.asarray(quad, dtype=np.float64)
    sides = np.linalg.norm(np.roll(q, -1, axis=0) - q, axis=1)
    top, right, bottom, left = sides
    angles = []
    for i in range(4):
        a = q[(i - 1) % 4] - q[i]
        b = q[(i + 1) % 4] - q[i]
        c = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))
        angles.append(math.degrees(math.acos(max(-1.0, min(1.0, c)))))
    return {
        "sides": [round(float(s), 2) for s in sides],
        "angles": [round(a, 2) for a in angles],
        "width": round(float((top + bottom) / 2), 2),
        "height": round(float((left + right) / 2), 2),
        "ratio_h_over_w": round(float(((left + right) / 2) / ((top + bottom) / 2 + 1e-9)), 4),
        "max_angle_dev": round(float(max(abs(a - 90.0) for a in angles)), 2),
    }


# --------------------------------------------------------------------------
# warp
# --------------------------------------------------------------------------
def bilinear_sample(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    h, w = arr.shape[:2]
    inside = (xs >= 0) & (xs <= w - 1) & (ys >= 0) & (ys <= h - 1)
    x0 = np.clip(np.floor(xs), 0, w - 1).astype(np.int64)
    y0 = np.clip(np.floor(ys), 0, h - 1).astype(np.int64)
    x1 = np.clip(x0 + 1, 0, w - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    fx = np.clip(xs - x0, 0, 1)
    fy = np.clip(ys - y0, 0, 1)
    out = (
        arr[y0, x0] * ((1 - fx) * (1 - fy))[..., None]
        + arr[y0, x1] * (fx * (1 - fy))[..., None]
        + arr[y1, x0] * ((1 - fx) * fy)[..., None]
        + arr[y1, x1] * (fx * fy)[..., None]
    )
    return out, inside


def warp_quad(img: Image.Image, quad: Sequence[Sequence[float]], out_w: int, out_h: int,
              border: int = 0, ssaa: int = 1) -> Tuple[Image.Image, np.ndarray]:
    """Rectify the quad to an out_w x out_h image using inverse mapping.

    ssaa>1 warps at N× resolution then downsamples with LANCZOS: this is the
    cheap fix for the moiré/aliasing seen when a 1966px brick is resampled to
    1024px (see out/research/perspective/report.md).
    """
    if ssaa > 1:
        big, _ = warp_quad(img, quad, out_w * ssaa, out_h * ssaa, border=0, ssaa=1)
        small = np.asarray(big.resize((out_w, out_h), Image.LANCZOS), dtype=np.uint8)
        if border:
            small[:border] = 0
            small[-border:] = 0
            small[:, :border] = 0
            small[:, -border:] = 0
        src = np.asarray(quad, dtype=np.float64)
        dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float64)
        return Image.fromarray(small), homography(src, dst)
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    src = np.asarray(quad, dtype=np.float64)
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype=np.float64)
    H = homography(src, dst)          # src -> dst
    Hs = np.linalg.inv(H)             # dst -> src
    yy, xx = np.mgrid[0:out_h, 0:out_w]
    ones = np.ones(out_w * out_h)
    q = np.stack([xx.ravel(), yy.ravel(), ones], axis=1) @ Hs.T
    sx = q[:, 0] / q[:, 2]
    sy = q[:, 1] / q[:, 2]
    vals, inside = bilinear_sample(arr, sx, sy)
    out = np.zeros((out_h, out_w, 3), dtype=np.uint8)
    out.reshape(-1, 3)[inside] = np.clip(vals[inside], 0, 255).astype(np.uint8)
    if border:
        out[:border] = 0
        out[-border:] = 0
        out[:, :border] = 0
        out[:, -border:] = 0
    return Image.fromarray(out), H


# --------------------------------------------------------------------------
# metrics
# --------------------------------------------------------------------------
def gradient_mag(gray: np.ndarray) -> np.ndarray:
    g = gray.astype(np.float32)
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = (g[:, 2:] - g[:, :-2]) / 2.0
    gy[1:-1, :] = (g[2:, :] - g[:-2, :]) / 2.0
    return np.sqrt(gx * gx + gy * gy)


def metrics_image(path: str, expect_ratio: float | None = None) -> dict:
    img = load_rgb(path)
    arr = np.asarray(img, dtype=np.float32)
    gray = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
    h, w = gray.shape
    lap = (gray[1:-1, 1:-1] * 4 - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:])
    res = {
        "path": os.path.abspath(path),
        "size": [int(w), int(h)],
        "long_side": int(max(w, h)),
        "aspect": round(w / h, 4),
        "sharpness_lapvar": round(float(lap.var()), 1),
        "mean_luma": round(float(gray.mean()), 1),
    }
    if expect_ratio:
        res["ratio_dev_pct"] = round(abs(w / h - expect_ratio) / expect_ratio * 100, 2)
    return res


# --------------------------------------------------------------------------
# drawing
# --------------------------------------------------------------------------
def draw_grid(img: Image.Image, step: int, label: bool = True) -> Image.Image:
    im = img.copy()
    d = ImageDraw.Draw(im)
    w, h = im.size
    f = font(max(12, int(min(w, h) / 55)))
    for x in range(0, w, step):
        d.line([(x, 0), (x, h)], fill=(255, 0, 255, 180), width=max(1, w // 900))
        if label:
            for y in range(0, h, step):
                d.text((x + 4, y + 2), f"{x},{y}", font=f, fill=(255, 255, 0))
    for y in range(0, h, step):
        d.line([(0, y), (w, y)], fill=(0, 255, 255, 180), width=max(1, h // 900))
    return im


def contact_sheet(items: List[Tuple[str, Image.Image]], out: str, cols: int = 4,
                  thumb: int = 280) -> str:
    if not items:
        raise SystemExit("no items")
    rows = (len(items) + cols - 1) // cols
    pad = 8
    W = cols * thumb + (cols + 1) * pad
    H = rows * (thumb + 28) + (rows + 1) * pad
    sheet = Image.new("RGB", (W, H), (250, 250, 250))
    d = ImageDraw.Draw(sheet)
    f = font(18)
    for i, (label, im) in enumerate(items):
        r, c = divmod(i, cols)
        x = pad + c * (thumb + pad)
        y = pad + r * (thumb + 28 + pad)
        t = im.copy()
        t.thumbnail((thumb, thumb), Image.LANCZOS)
        sheet.paste(t, (x + (thumb - t.width) // 2, y + (thumb - t.height) // 2))
        d.text((x + 2, y + thumb + 2), label, font=f, fill=(20, 20, 20))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sheet.save(out)
    return out


def draw_ruler(img: Image.Image, step: int = 200, label: int = 500) -> Image.Image:
    """Clean coordinate reference: faint grid + ticks/labels along the top and left edges."""
    im = img.copy()
    d = ImageDraw.Draw(im, "RGBA")
    w, h = im.size
    lw = max(1, min(w, h) // 1200)
    for x in range(step, w, step):
        d.line([(x, 0), (x, h)], fill=(255, 0, 255, 60), width=lw)
    for y in range(step, h, step):
        d.line([(0, y), (w, y)], fill=(0, 255, 255, 60), width=lw)
    f = font(max(14, min(w, h) // 45))
    for x in range(0, w, label):
        d.line([(x, 0), (x, max(30, h // 60))], fill=(255, 0, 0, 255), width=2 * lw)
        d.text((x + 3, 2), str(x), font=f, fill=(255, 255, 0, 255))
    for y in range(0, h, label):
        d.line([(0, y), (max(30, w // 60), y)], fill=(0, 0, 255, 255), width=2 * lw)
        d.text((2, y + 2), str(y), font=f, fill=(255, 255, 0, 255))
    return im


def draw_percent_grid(img: Image.Image, step: float = 0.05, max_side: int = 1400) -> Image.Image:
    """Normalized 0-1 grid: the VLM reads corners as fractions, not pixels.

    Lines every `step`; labels every 2*step (0.1, 0.2, ...). This is what made
    the same model locate long bricks correctly in the 2026-11-10 self-test.
    """
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    d = ImageDraw.Draw(im, "RGBA")
    w, h = im.size
    lw = max(1, min(w, h) // 700)
    f = font(max(13, min(w, h) // 60))
    n = int(round(1.0 / step))
    for i in range(1, n):
        x, y = round(w * i * step), round(h * i * step)
        d.line([(x, 0), (x, h)], fill=(255, 0, 0, 90), width=lw)
        d.line([(0, y), (w, y)], fill=(0, 160, 255, 90), width=lw)
        val = i * step
        if abs(val * 10 - round(val * 10)) < 1e-6:  # label every 0.1
            d.text((x + 2, 2), f"{val:.1f}", font=f, fill=(255, 255, 0, 255))
            d.text((2, y + 1), f"{val:.1f}", font=f, fill=(255, 255, 0, 255))
    d.text((2, 2), "0", font=f, fill=(255, 255, 0, 255))
    return im


def border_residue(arr: np.ndarray, band: int = 4) -> dict:
    """Compare the outer band with the adjacent inner band, per side (0..1 scale)."""
    a = arr.astype(np.float32)
    res = {}
    for side in ("top", "bottom", "left", "right"):
        if side == "top":
            outer, inner = a[:band], a[band:2 * band]
        elif side == "bottom":
            outer, inner = a[-band:], a[-2 * band:-band]
        elif side == "left":
            outer, inner = a[:, :band], a[:, band:2 * band]
        else:
            outer, inner = a[:, -band:], a[:, -2 * band:-band]
        diff = np.abs(outer.mean(axis=(0, 1)) - inner.mean(axis=(0, 1))).mean() / 255.0
        res[side] = round(float(diff), 4)
    res["mean"] = round(float(np.mean(list(res.values()))), 4)
    return res


def combined_preview(img: Image.Image, quad: Sequence[Sequence[float]], warp: Image.Image,
                     max_side: int = 1600) -> Image.Image:
    src = draw_spec(img, {"quads": [{"pts": quad, "label": "crop", "color": [0, 200, 255]}]})
    h = max_side // 2
    src.thumbnail((h, h), Image.LANCZOS)
    wr = warp.copy()
    wr.thumbnail((h, h), Image.LANCZOS)
    gap = 12
    W = src.width + wr.width + gap * 3
    H = max(src.height, wr.height) + gap * 2
    sheet = Image.new("RGB", (W, H), (248, 248, 248))
    sheet.paste(src, (gap, gap + (H - gap * 2 - src.height) // 2))
    sheet.paste(wr, (gap * 2 + src.width, gap + (H - gap * 2 - wr.height) // 2))
    d = ImageDraw.Draw(sheet)
    f = font(20)
    d.text((gap, 2), "source + crop quad", font=f, fill=(20, 20, 20))
    d.text((gap * 2 + src.width, 2), "rectified", font=f, fill=(20, 20, 20))
    return sheet


def edge_strips(img: Image.Image, quad: Sequence[Sequence[float]], *, band: float = 50.0,
                width: int = 900, height: int = 150) -> Image.Image:
    """Four rectified edge strips. Top of each strip = outside, bottom = inside."""
    arr = np.asarray(img.convert("RGB"), dtype=np.float32)
    q = np.asarray(quad, dtype=np.float64)
    labels = ["TOP", "RIGHT", "BOTTOM", "LEFT"]
    strips = []
    for i in range(4):
        p1 = q[i]
        p2 = q[(i + 1) % 4]
        d = p2 - p1
        L = float(np.linalg.norm(d))
        d = d / (L + 1e-9)
        n = np.array([-d[1], d[0]])          # inward for clockwise TL,TR,BR,BL
        ts = np.linspace(0.02, 0.98, width) * L
        offs = np.linspace(-band, band, height)
        pts = p1[None, None, :] + ts[:, None, None] * d[None, None, :] + offs[None, :, None] * n[None, None, :]
        xs = pts[..., 0].ravel()
        ys = pts[..., 1].ravel()
        out = np.zeros((len(ts) * len(offs), 3), dtype=np.float32)
        inside = (xs >= 0) & (xs <= arr.shape[1] - 1) & (ys >= 0) & (ys <= arr.shape[0] - 1)
        for ch in range(3):
            v = bilinear(arr[..., ch], xs, ys)
            out[:, ch] = v
        out[~inside] = 0
        strip = out.reshape(len(ts), len(offs), 3).transpose(1, 0, 2)
        strips.append(Image.fromarray(np.clip(strip, 0, 255).astype(np.uint8)))

    pad = 24
    W = width + 130
    H = len(strips) * (height + pad) + pad
    sheet = Image.new("RGB", (W, H), (245, 245, 245))
    d = ImageDraw.Draw(sheet)
    f = font(18)
    for i, (lab, st) in enumerate(zip(labels, strips)):
        y = pad + i * (height + pad)
        sheet.paste(st, (120, y))
        d.text((8, y + height // 2), lab, font=f, fill=(20, 20, 20))
        d.line([(120, y + height // 2), (120 + width, y + height // 2)], fill=(255, 0, 0), width=2)
        d.text((120, y - 16), "outside / inside", font=font(12), fill=(90, 90, 90))
    return sheet


def draw_spec(img: Image.Image, spec: dict) -> Image.Image:
    im = img.copy()
    d = ImageDraw.Draw(im)
    w, h = im.size
    scale = min(w, h)
    lw = max(2, scale // 350)
    f = font(max(14, scale // 40))
    colors = [(255, 0, 0), (0, 255, 0), (0, 128, 255), (255, 0, 255), (255, 255, 0), (0, 255, 255)]
    for i, q in enumerate(spec.get("quads", [])):
        pts = [tuple(map(float, p)) for p in q["pts"]]
        d.polygon(pts, outline=colors[i % len(colors)], width=lw)
        if q.get("label"):
            cx = sum(p[0] for p in pts) / 4
            cy = sum(p[1] for p in pts) / 4
            d.text((cx, cy), q["label"], font=f, fill=(255, 255, 255), anchor="mm",
                   stroke_width=2, stroke_fill=(0, 0, 0))
    for i, ln in enumerate(spec.get("lines", [])):
        p1 = tuple(map(float, ln["p1"]))
        p2 = tuple(map(float, ln["p2"]))
        col = tuple(ln.get("color", colors[i % len(colors)]))
        d.line([p1, p2], fill=col, width=lw)
        if ln.get("label"):
            d.text(((p1[0] + p2[0]) / 2, (p1[1] + p2[1]) / 2), ln["label"], font=f,
                   fill=col, anchor="mm", stroke_width=2, stroke_fill=(0, 0, 0))
    for i, pt in enumerate(spec.get("points", [])):
        x, y = map(float, pt["xy"])
        r = max(6, scale // 120)
        col = tuple(pt.get("color", colors[i % len(colors)]))
        d.ellipse([x - r, y - r, x + r, y + r], outline=col, width=lw)
        if pt.get("label"):
            d.text((x + r + 2, y - r - 2), pt["label"], font=f, fill=col,
                   stroke_width=2, stroke_fill=(0, 0, 0))
    return im


# --------------------------------------------------------------------------
# cli
# --------------------------------------------------------------------------
def parse_quad(s: str) -> List[List[float]]:
    parts = [float(v) for v in s.replace(";", ",").split(",") if v.strip() != ""]
    if len(parts) != 8:
        raise SystemExit("quad needs 8 numbers: x1,y1,x2,y2,x3,y3,x4,y4 (TL,TR,BR,BL)")
    return [parts[i:i + 2] for i in range(0, 8, 2)]


def main(argv: List[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="hua-zhuan cleaning geometry tools")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("info")
    p.add_argument("img")

    p = sub.add_parser("grid")
    p.add_argument("img")
    p.add_argument("--out", required=True)
    p.add_argument("--step", type=int, default=240)
    p.add_argument("--max", type=int, default=1400)

    p = sub.add_parser("overlay")
    p.add_argument("img")
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--max", type=int, default=1400)

    p = sub.add_parser("warp")
    p.add_argument("img")
    p.add_argument("--quad", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--mode", choices=["A", "B", "raw"], default="A")
    p.add_argument("--ratio", type=float, default=0.0, help="B mode: width/height override")
    p.add_argument("--border", type=int, default=0)

    p = sub.add_parser("metrics")
    p.add_argument("img")
    p.add_argument("--expect-ratio", type=float, default=0.0)

    p = sub.add_parser("crop")
    p.add_argument("img")
    p.add_argument("--box", required=True, help="x0,y0,x1,y1")
    p.add_argument("--out", required=True)
    p.add_argument("--max", type=int, default=1400)

    p = sub.add_parser("snap")
    p.add_argument("img")
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--overlay", default="")
    p.add_argument("--radius", type=float, default=60.0)
    p.add_argument("--stations", type=int, default=140)
    p.add_argument("--angle", type=float, default=3.0)
    p.add_argument("--max", type=int, default=1400)

    p = sub.add_parser("cells")
    p.add_argument("img")
    p.add_argument("--spec", required=True)
    p.add_argument("--outdir", required=True)
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--contact", default="")
    p.add_argument("--min-side", type=int, default=300)
    p.add_argument("--mode", choices=["auto", "A", "B"], default="auto")
    p.add_argument("--snap", type=float, default=0.0,
                   help="snap each cell quad to nearby seams before completeness (px radius)")
    p.add_argument("--pad", type=float, default=0.0,
                   help="outward margin per side as a fraction of side length (max 0.05)")

    p = sub.add_parser("ruler")
    p.add_argument("img")
    p.add_argument("--out", required=True)
    p.add_argument("--max", type=int, default=1400)

    p = sub.add_parser("tile")
    p.add_argument("img")
    p.add_argument("--quad", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--preview", default="")
    p.add_argument("--size", type=int, default=1024)
    p.add_argument("--mode", choices=["A", "B"], default="A")
    p.add_argument("--ratio", type=float, default=0.0)
    p.add_argument("--inset", type=float, default=0.0)
    p.add_argument("--ssaa", type=int, default=1, help="supersample factor (2 fixes downscale moiré)")
    p.add_argument("--max", type=int, default=1600)

    p = sub.add_parser("edges")
    p.add_argument("img")
    p.add_argument("--quad", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--band", type=float, default=50.0)
    p.add_argument("--width", type=int, default=900)
    p.add_argument("--height", type=int, default=150)

    p = sub.add_parser("groups")
    p.add_argument("--cells", required=True, help="cells.json written by `cells`")
    p.add_argument("--image", required=True, help="source image the cells came from")
    p.add_argument("--outdir", required=True)
    p.add_argument("--threshold", type=float, default=0.78)
    p.add_argument("--block", type=int, default=1,
                   help="merge cells into N x N motif blocks (e.g. 2 for a 2x2 rotated motif)")

    p = sub.add_parser("match")
    p.add_argument("--cells", required=True)
    p.add_argument("--outdir", required=True)
    p.add_argument("--threshold", type=float, default=0.72)

    a = ap.parse_args(argv)
    if a.cmd == "info":
        im = load_rgb(a.img)
        print(json.dumps({"size": im.size, "path": os.path.abspath(a.img)}, ensure_ascii=False))
        return 0
    if a.cmd == "grid":
        im = load_rgb(a.img)
        im = draw_grid(im, a.step)
        print(json.dumps({"out": preview(im, a.out, a.max), "size": im.size}))
        return 0
    if a.cmd == "overlay":
        im = load_rgb(a.img)
        with open(a.spec, "r", encoding="utf-8-sig") as fh:
            spec = json.load(fh)
        im = draw_spec(im, spec)
        print(json.dumps({"out": preview(im, a.out, a.max), "size": im.size}))
        return 0
    if a.cmd == "warp":
        im = load_rgb(a.img)
        quad = parse_quad(a.quad)
        st = quad_side_stats(quad)
        if a.mode == "A" or a.mode == "raw":
            out = (a.size, a.size)
        else:  # B: keep ratio
            ratio = a.ratio if a.ratio > 0 else (st["width"] / max(st["height"], 1e-6))
            ratio = max(0.1, min(10.0, ratio))
            if ratio >= 1:
                out = (a.size, max(1, int(round(a.size / ratio))))
            else:
                out = (max(1, int(round(a.size * ratio))), a.size)
        res, H = warp_quad(im, quad, out[0], out[1], border=a.border)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        res.save(a.out)
        print(json.dumps({
            "out": os.path.abspath(a.out), "size": list(out), "mode": a.mode,
            "quad_stats": st, "H": [round(float(v), 6) for v in H.ravel()],
        }, ensure_ascii=False))
        return 0
    if a.cmd == "metrics":
        print(json.dumps(metrics_image(a.img, a.expect_ratio or None), ensure_ascii=False, indent=2))
        return 0
    if a.cmd == "ruler":
        im = load_rgb(a.img)
        print(json.dumps({"out": preview(draw_ruler(im), a.out, a.max), "size": im.size}))
        return 0

    if a.cmd == "groups":
        import patterns as P
        with open(a.cells, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
        all_cells = data["cells"]
        key = "framing_complete" if any("framing_complete" in c for c in all_cells) else "complete"
        complete = [c for c in all_cells if c.get(key, True)]
        partial = [c for c in all_cells if not c.get(key, True)]
        basis = complete
        if complete:
            res = P.group_cells(basis, threshold=a.threshold)
        else:
            res = {"n_kinds": 0, "n_cells": 0, "threshold": a.threshold,
                   "groups": [], "labels": [], "similarity": []}
        if a.block > 1 and complete:
            # group whole N x N motif blocks, then map the block group back to cells.
            # This merges the 4 rotations inside one motif AND across motifs of the same kind.
            os.makedirs(a.outdir, exist_ok=True)
            b = a.block
            cell_map = {(c["i"], c["j"]): c for c in complete}
            iis = sorted({c["i"] for c in complete})
            jjs = sorted({c["j"] for c in complete})
            block_records = []
            for bi in range(min(iis), max(iis) + 1, b):
                for bj in range(min(jjs), max(jjs) + 1, b):
                    members = [cell_map.get((bi + di, bj + dj))
                               for di in range(b) for dj in range(b)]
                    if any(m is None for m in members):
                        continue
                    canvas = Image.new("RGB", (b * 512, b * 512), (245, 245, 245))
                    for m in members:
                        im = Image.open(m["file"]).convert("RGB").resize((512, 512), Image.LANCZOS)
                        canvas.paste(im, ((m["i"] - bi) * 512, (m["j"] - bj) * 512))
                    path = os.path.join(a.outdir, f"block_{bi:02d}_{bj:02d}.png")
                    canvas.save(path)
                    xs = [p[0] for m in members for p in m["quad"]]
                    ys = [p[1] for m in members for p in m["quad"]]
                    block_records.append({
                        "i": bi, "j": bj, "file": path,
                        "quad": [[min(xs), min(ys)], [max(xs), min(ys)],
                                 [max(xs), max(ys)], [min(xs), max(ys)]],
                        "native_long": max(max(xs) - min(xs), max(ys) - min(ys)),
                    })
            if block_records:
                bres = P.group_cells(block_records, threshold=a.threshold)
                bmap = {(br["i"], br["j"]): int(lab)
                        for br, lab in zip(block_records, bres["labels"])}
                labels = []
                for c in complete:
                    bi = (c["i"] // b) * b
                    bj = (c["j"] // b) * b
                    labels.append(bmap.get((bi, bj), 0))
                order = {}
                newlabels = []
                for lab in labels:
                    if lab not in order:
                        order[lab] = len(order)
                    newlabels.append(order[lab])
                res["labels"] = newlabels
                res["groups"] = P.regroup(complete, newlabels)
                res["n_kinds"] = len(res["groups"])
                res["n_cells"] = len(complete)
                res["block"] = b
                res["blocks"] = [{"i": br["i"], "j": br["j"], "file": br["file"],
                                  "group": order.get(bmap[(br["i"], br["j"])], 0)}
                                 for br in block_records]
        res["n_complete"] = len(complete)
        res["n_partial"] = len(partial)
        res["framing_incomplete"] = []
        for c in partial:
            xs = [p[0] for p in c["quad"]]
            ys = [p[1] for p in c["quad"]]
            res["framing_incomplete"].append({
                "i": c["i"], "j": c["j"],
                "bbox": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
                "center": [round(sum(xs) / 4, 1), round(sum(ys) / 4, 1)],
                "border_sides": c.get("border_sides", []),
                "cut_ratio": c.get("cut_ratio"),
                "frame_margin_px": c.get("frame_margin_px"),
                "visible_frac": c.get("visible_frac", 1.0),
            })
        res["partial_cells"] = res["framing_incomplete"]  # backward-compatible alias

        # evidence: is each incomplete cell a piece of a complete tile?
        try:
            import match as MM
            mr = MM.match_cells(all_cells, threshold=0.72)
            mmap = {(m["pi"], m["pj"]): m for m in mr["matches"]}
            for rec in res["framing_incomplete"]:
                m = mmap.get((rec["i"], rec["j"]))
                if m:
                    rec["matched_complete"] = [m.get("i"), m.get("j")]
                    rec["match_score"] = m.get("score")
                    rec["match_transform"] = m.get("transform")
                    rec["same_pattern"] = bool(m.get("same_pattern"))
                    rec["match_status"] = "same" if m.get("same_pattern") else "unmatched"
            res["match_summary"] = {"n_same": mr["n_same"], "n_unmatched": mr["n_unmatched"],
                                    "threshold": mr["threshold"],
                                    "note": "unmatched 只表示没匹配上，不等于不同纹样"}
        except Exception as e:  # noqa: BLE001
            res["match_summary"] = {"error": str(e)}

        # selection: centre / area / sharpness, on complete cells only
        im_src = load_rgb(a.image)
        W, H = im_src.size
        diag = (W * W + H * H) ** 0.5

        def cell_metrics(c):
            q = np.asarray(c["quad"], dtype=np.float64)
            cx, cy = q.mean(axis=0)
            dist = ((cx - W / 2) ** 2 + (cy - H / 2) ** 2) ** 0.5
            center_score = max(0.0, 1.0 - dist / (diag / 2))
            area = abs(float(np.dot(q[:, 0], np.roll(q[:, 1], -1)) -
                             np.dot(q[:, 1], np.roll(q[:, 0], -1)))) / 2
            sharp = float(metrics_image(c["file"])["sharpness_lapvar"])
            return center_score, area, sharp

        selected = []
        if complete:
            gid = {}
            for g in res["groups"]:
                for m in g["cells"]:
                    gid[(m["i"], m["j"])] = g["group"]
            scored = [(c,) + cell_metrics(c) for c in complete]
            max_area = max(s[2] for s in scored) or 1.0
            max_sharp = max(s[3] for s in scored) or 1.0
            for c, cs, area, sharp in scored:
                score = 0.5 * cs + 0.3 * area / max_area + 0.2 * sharp / max_sharp
                selected.append({"i": c["i"], "j": c["j"], "file": c["file"],
                                 "group": gid.get((c["i"], c["j"])),
                                 "bbox": [min(p[0] for p in c["quad"]), min(p[1] for p in c["quad"]),
                                          max(p[0] for p in c["quad"]), max(p[1] for p in c["quad"])],
                                 "center": [round(sum(p[0] for p in c["quad"]) / 4, 1),
                                            round(sum(p[1] for p in c["quad"]) / 4, 1)],
                                 "score": round(float(score), 4)})
            selected.sort(key=lambda x: -x["score"])
            scene = "wall" if len(complete) >= 2 else "single"
        else:
            # nothing complete: deliver the least-cut cell as best effort (requirement §6)
            best = sorted(partial, key=lambda c: (c.get("cut_ratio") or 1.0))[:1]
            for c in best:
                selected.append({"i": c["i"], "j": c["j"], "file": c["file"], "group": None,
                                 "bbox": [min(p[0] for p in c["quad"]), min(p[1] for p in c["quad"]),
                                          max(p[0] for p in c["quad"]), max(p[1] for p in c["quad"])],
                                 "score": round(float(1.0 - (c.get("cut_ratio") or 1.0)), 4),
                                 "best_effort": True})
            scene = "none"
        res["selected"] = selected
        res["scene_mode"] = scene

        os.makedirs(a.outdir, exist_ok=True)
        res["overlay"] = P.group_overlay(a.image, basis, res["labels"],
                                         os.path.join(a.outdir, "groups_overlay.png"),
                                         partial=partial)
        if res["groups"]:
            res["contact"] = P.group_contact(res["groups"], os.path.join(a.outdir, "groups_contact.png"))
        else:
            res["contact"] = ""
        out_json = os.path.join(a.outdir, "groups.json")
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
        print(json.dumps({"n_kinds": res["n_kinds"], "n_cells": res["n_cells"],
                          "n_complete": res["n_complete"], "n_partial": res["n_partial"],
                          "scene_mode": res["scene_mode"],
                          "groups": [{"group": g["group"], "count": g["count"],
                                      "center": g["center"], "bbox": g["bbox"]} for g in res["groups"]],
                          "selected": res["selected"],
                          "framing_incomplete": res["framing_incomplete"],
                          "match_summary": res.get("match_summary"),
                          "overlay": res["overlay"], "contact": res["contact"],
                          "groups_json": out_json}, ensure_ascii=False))
        return 0

    if a.cmd == "match":
        import match as M
        with open(a.cells, "r", encoding="utf-8-sig") as fh:
            cells = json.load(fh)["cells"]
        res = M.match_cells(cells, threshold=a.threshold)
        os.makedirs(a.outdir, exist_ok=True)
        res["contact"] = M.contact(res["matches"], os.path.join(a.outdir, "match_contact.jpg"))
        out_json = os.path.join(a.outdir, "matches.json")
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
        print(json.dumps({"n_complete": res["complete"], "n_partial": res["partial"],
                          "n_same": res["n_same"], "n_unmatched": res["n_unmatched"],
                          "threshold": res["threshold"],
                          "matches": [{"p": [m["pi"], m["pj"]], "c": [m.get("i"), m.get("j")],
                                       "score": m.get("score"), "same": m.get("same_pattern")}
                                      for m in res["matches"]],
                          "contact": res["contact"], "matches_json": out_json}, ensure_ascii=False))
        return 0

    if a.cmd == "edges":
        im = load_rgb(a.img)
        sheet = edge_strips(im, parse_quad(a.quad), band=a.band, width=a.width, height=a.height)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        sheet.save(a.out)
        print(json.dumps({"out": os.path.abspath(a.out), "size": list(sheet.size)}))
        return 0

    if a.cmd == "tile":
        im = load_rgb(a.img)
        quad = parse_quad(a.quad)
        q = np.asarray(quad, dtype=np.float64)
        if a.inset > 0:
            for i in range(4):
                e_prev = q[i] - q[(i - 1) % 4]
                e_next = q[(i + 1) % 4] - q[i]
                nn_prev = np.array([-e_prev[1], e_prev[0]])
                nn_next = np.array([-e_next[1], e_next[0]])
                nn_prev /= (np.linalg.norm(nn_prev) + 1e-9)
                nn_next /= (np.linalg.norm(nn_next) + 1e-9)
                # inward normals of a clockwise TL,TR,BR,BL quad are (-dy, dx)
                bis = nn_prev + nn_next
                bis /= (np.linalg.norm(bis) + 1e-9)
                q[i] = q[i] + bis * a.inset * 1.2
        st = quad_side_stats(q)
        if a.mode == "A":
            out = (a.size, a.size)
        else:
            ratio = a.ratio if a.ratio > 0 else (st["width"] / max(st["height"], 1e-6))
            ratio = max(0.1, min(10.0, ratio))
            if ratio >= 1:
                out = (a.size, max(1, int(round(a.size / ratio))))
            else:
                out = (max(1, int(round(a.size * ratio))), a.size)
        native = max(st["width"], st["height"])
        if native < max(out):
            # never interpolate upward: keep native resolution
            scale = native / max(out)
            out = (max(1, int(round(out[0] * scale))), max(1, int(round(out[1] * scale))))
        res_img, _ = warp_quad(im, q, out[0], out[1], ssaa=max(1, a.ssaa))
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        res_img.save(a.out)
        arr = np.asarray(res_img, dtype=np.float32)
        gray = 0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]
        lap = gray[1:-1, 1:-1] * 4 - gray[:-2, 1:-1] - gray[2:, 1:-1] - gray[1:-1, :-2] - gray[1:-1, 2:]
        meta = {
            "out": os.path.abspath(a.out), "size": list(out), "mode": a.mode,
            "quad": [[round(float(v), 2) for v in p] for p in q], "quad_stats": st,
            "native_long": round(float(native), 1),
            "upscaled": bool(native < max(out)),
            "aspect": round(out[0] / out[1], 4),
            "border_residue": border_residue(arr),
            "sharpness_lapvar": round(float(lap.var()), 1),
        }
        if a.preview:
            meta["preview"] = preview(combined_preview(im, q, res_img, a.max), a.preview, a.max)
        print(json.dumps(meta, ensure_ascii=False))
        return 0

    if a.cmd == "snap":
        import seams as S
        im = load_rgb(a.img)
        arr = np.asarray(im, dtype=np.float32) / 255.0
        gray = (0.299 * arr[..., 0] + 0.587 * arr[..., 1] + 0.114 * arr[..., 2]).astype(np.float32)
        with open(a.spec, "r", encoding="utf-8-sig") as fh:
            spec = json.load(fh)
        res = {"image": os.path.abspath(a.img), "size": list(im.size), "lines": [], "quads": []}
        for ln in spec.get("lines", []):
            r = S.snap_line_global(gray, ln["p1"], ln["p2"], radius=a.radius,
                                   stations=a.stations, angle_deg=a.angle)
            r["label"] = ln.get("label", "")
            res["lines"].append(r)
        for q in spec.get("quads", []):
            r = S.snap_quad_global(gray, q["pts"], radius=a.radius,
                                   stations=a.stations, angle_deg=a.angle)
            r["label"] = q.get("label", "")
            res["quads"].append(r)
        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        with open(a.out, "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
        if a.overlay:
            ospec = {"lines": [], "points": [], "quads": []}
            for ln in spec.get("lines", []):
                ospec["lines"].append({"p1": ln["p1"], "p2": ln["p2"], "color": [255, 0, 0]})
            for r in res["lines"]:
                ospec["lines"].append({"p1": r["line"][0], "p2": r["line"][1],
                                       "label": r["label"], "color": [0, 200, 255]})
            for q in spec.get("quads", []):
                ospec["quads"].append({"pts": q["pts"], "color": [255, 0, 0]})
            for r in res["quads"]:
                ospec["quads"].append({"pts": r["quad"], "label": r["label"], "color": [0, 200, 255]})
            preview(draw_spec(im, ospec), a.overlay, a.max)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if a.cmd == "cells":
        import seams as S
        im = load_rgb(a.img)
        W, H = im.size
        snap_px = float(getattr(a, "snap", 0) or 0)
        gx = gy = None
        if snap_px > 0:
            gray = S.load_gray(a.img)
            gx, gy = S.gradient_maps(gray)
        with open(a.spec, "r", encoding="utf-8-sig") as fh:
            spec = json.load(fh)
        vs, hs = [], []
        for ln in spec.get("lines", []):
            if "line" in ln:
                (x1, y1), (x2, y2) = ln["line"]
            else:
                (x1, y1), (x2, y2) = ln["p1"], ln["p2"]
            rec = {"line": (np.array([x1, y1], float),
                            (np.array([x2, y2], float) - np.array([x1, y1], float)) /
                            (np.linalg.norm(np.array([x2, y2], float) - np.array([x1, y1], float)) + 1e-9)),
                   "mid": ((x1 + x2) / 2, (y1 + y2) / 2), "label": ln.get("label", ""),
                   # kind="seam" overrides the frame heuristic: a real seam can sit ON the frame
                   # (panel border).  Omitted/other -> auto: on-frame means a cut line.
                   "border": bool((abs(x1) < 3 and abs(x2) < 3) or (abs(x1 - W) < 3 and abs(x2 - W) < 3) or
                                  (abs(y1) < 3 and abs(y2) < 3) or (abs(y1 - H) < 3 and abs(y2 - H) < 3))
                             and ln.get("kind") != "seam"}
            if abs(y2 - y1) >= abs(x2 - x1):
                vs.append(rec)
            else:
                hs.append(rec)
        vs.sort(key=lambda r: r["mid"][0])
        hs.sort(key=lambda r: r["mid"][1])
        os.makedirs(a.outdir, exist_ok=True)
        cells = []
        items = []
        for i in range(len(vs) - 1):
            for j in range(len(hs) - 1):
                try:
                    tl = S.intersect(vs[i]["line"], hs[j]["line"])
                    tr = S.intersect(vs[i + 1]["line"], hs[j]["line"])
                    br = S.intersect(vs[i + 1]["line"], hs[j + 1]["line"])
                    bl = S.intersect(vs[i]["line"], hs[j + 1]["line"])
                except np.linalg.LinAlgError:
                    continue
                quad = np.array([tl, tr, br, bl])
                snap_used = False
                snap_radius = 0.0
                support_before = None
                if snap_px > 0:
                    try:
                        s1 = quad_side_stats(quad)
                        support_before = sum(
                            S.edge_support(gx, gy, quad[k], quad[(k + 1) % 4])["support"]
                            for k in range(4)) / 4
                        # 自适应半径：支撑高=线准，用小半径；支撑低=线偏，用大半径
                        snap_radius = snap_px
                        if support_before < 0.55:
                            snap_radius = max(snap_radius, 30.0)
                        elif support_before < 0.78:
                            snap_radius = max(snap_radius, 20.0)
                        snap_radius = min(snap_radius, max(8.0, 0.2 * min(s1["width"], s1["height"])))
                        rr = S.snap_quad_grad(gx, gy, quad, radius=snap_radius,
                                              angle_deg=1.0, stations=100)
                        q2 = np.asarray(rr["quad"], dtype=np.float64)
                        s2 = quad_side_stats(q2)
                        a1 = abs(float(np.dot(quad[:, 0], np.roll(quad[:, 1], -1)) -
                                       np.dot(quad[:, 1], np.roll(quad[:, 0], -1)))) / 2
                        a2 = abs(float(np.dot(q2[:, 0], np.roll(q2[:, 1], -1)) -
                                       np.dot(q2[:, 1], np.roll(q2[:, 0], -1)))) / 2
                        # 受控吸附：不许塌边、不许面积暴变、不许角度歪太多
                        if (min(s2["width"], s2["height"]) >= 0.6 * min(s1["width"], s1["height"])
                                and 0.65 <= a2 / max(a1, 1e-6) <= 1.45
                                and s2["max_angle_dev"] < 25):
                            quad = q2
                            snap_used = True
                    except Exception:  # noqa: BLE001
                        pass
                pad = max(0.0, float(getattr(a, "pad", 0.0) or 0.0))
                crop_quad = CM.expand_quad(quad, pad) if pad > 0 else quad.copy()
                cut = CM.evaluate(quad, crop_quad, image_size=(W, H), margin_limit=0.05)
                inside_mask = ((quad[:, 0] >= -1) & (quad[:, 0] <= W) &
                               (quad[:, 1] >= -1) & (quad[:, 1] <= H))
                inside_frac = float(inside_mask.mean())
                border_sides = []
                if hs[j]["border"]:
                    border_sides.append("top")
                if vs[i + 1]["border"]:
                    border_sides.append("right")
                if hs[j + 1]["border"]:
                    border_sides.append("bottom")
                if vs[i]["border"]:
                    border_sides.append("left")
                uses_border = bool(border_sides)
                # a real seam may sit ON the frame (panel border): then the frame
                # side is not a cut and must not count against the margin.
                left_seam = (not vs[i]["border"]) and abs(vs[i]["mid"][0]) < 3
                right_seam = (not vs[i + 1]["border"]) and abs(vs[i + 1]["mid"][0] - W) < 3
                top_seam = (not hs[j]["border"]) and abs(hs[j]["mid"][1]) < 3
                bottom_seam = (not hs[j + 1]["border"]) and abs(hs[j + 1]["mid"][1] - H) < 3
                margins = []
                for p in quad:
                    if not left_seam:
                        margins.append(p[0])
                    if not right_seam:
                        margins.append(W - p[0])
                    if not top_seam:
                        margins.append(p[1])
                    if not bottom_seam:
                        margins.append(H - p[1])
                frame_margin = float(min(margins)) if margins else 1e9
                # per-side fraction inside the frame
                edge_fracs = []
                for k in range(4):
                    pa = quad[k]
                    pb = quad[(k + 1) % 4]
                    tsamp = np.linspace(0.02, 0.98, 24)
                    pts_s = pa[None, :] + tsamp[:, None] * (pb - pa)[None, :]
                    edge_fracs.append(float(((pts_s[:, 0] >= 0) & (pts_s[:, 0] <= W) &
                                             (pts_s[:, 1] >= 0) & (pts_s[:, 1] <= H)).mean()))
                st = quad_side_stats(quad)
                native = max(st["width"], st["height"])
                if inside_frac < 0.25 or native < a.min_side:
                    continue
                # nominal tile spacing from real seams only (border lines skew the median)
                vxs = sorted(r["mid"][0] for r in vs if not r["border"])
                hys = sorted(r["mid"][1] for r in hs if not r["border"])
                if len(vxs) < 2:
                    vxs = sorted(r["mid"][0] for r in vs)
                if len(hys) < 2:
                    hys = sorted(r["mid"][1] for r in hs)
                vsp = [b2 - a2 for a2, b2 in zip(vxs, vxs[1:]) if b2 - a2 > 20]
                hsp = [b2 - a2 for a2, b2 in zip(hys, hys[1:]) if b2 - a2 > 20]
                nom_w = float(np.median(vsp)) if vsp else st["width"]
                nom_h = float(np.median(hsp)) if hsp else st["height"]
                visible_w = min(st["width"], nom_w)
                visible_h = min(st["height"], nom_h)
                cut_ratio = float(np.clip(1.0 - (visible_w / max(nom_w, 1e-6)) *
                                          (visible_h / max(nom_h, 1e-6)), 0.0, 0.99))
                margin_min = max(8.0, 0.003 * min(W, H))
                framing_complete = bool(
                    (not border_sides) and inside_frac >= 0.999 and frame_margin >= margin_min
                    and min(st["width"], st["height"]) >= 64
                    and 0.15 <= st["width"] / max(st["height"], 1e-6) <= 6.7
                    and min(edge_fracs) >= 0.9 and cut["ok"])
                cell_mode = a.mode
                if cell_mode == "auto":
                    cell_mode = "A" if 0.92 <= st["width"] / max(st["height"], 1e-6) <= 1.08 else "B"
                if cell_mode == "A":
                    out_w = out_h = int(min(a.size, native))
                else:
                    long_side = int(min(a.size, native))
                    ratio = st["width"] / max(st["height"], 1e-6)
                    ratio = max(0.2, min(5.0, ratio))
                    if ratio >= 1:
                        out_w, out_h = long_side, max(1, int(round(long_side / ratio)))
                    else:
                        out_w, out_h = max(1, int(round(long_side * ratio))), long_side
                if min(out_w, out_h) < 64:
                    continue
                img_c, _ = warp_quad(im, crop_quad, out_w, out_h)
                name = f"cell_i{i:02d}_j{j:02d}.png"
                path = os.path.join(a.outdir, name)
                img_c.save(path)
                cells.append({
                    "i": i, "j": j, "file": path, "quad": [[round(float(v), 2) for v in p] for p in quad],
                    "crop_quad": [[round(float(v), 2) for v in p] for p in crop_quad],
                    "pad": round(pad, 4), "cut": cut,
                    "mode": cell_mode, "size": [out_w, out_h], "native_long": round(float(native), 1),
                    "aspect": round(st["width"] / max(st["height"], 1e-6), 4),
                    "upscaled": bool(native < max(out_w, out_h)),
                    "framing_complete": framing_complete,
                    "complete": framing_complete,
                    "snap_used": snap_used,
                    "snap_px": snap_px,
                    "snap_radius": round(float(snap_radius), 1),
                    "support_before": None if support_before is None else round(float(support_before), 3),
                    "border_limited": uses_border,
                    "border_sides": border_sides,
                    "frame_margin_px": round(frame_margin, 1),
                    "edge_frac": round(min(edge_fracs), 3),
                    "cut_ratio": round(cut_ratio, 3),
                    "visible_frac": round(inside_frac, 3),
                    "sliver": False,
                    "quad_stats": st,
                })
                items.append((f"i{i} j{j} {cell_mode}", img_c))
        # A geometrically-in-frame cell can still be a tiny sliver of a pattern
        # (e.g. a fallback grid line close to another).  Reject cells far below
        # the nominal tile size before grouping.
        if len(cells) >= 2:
            med_w = float(np.median([c["quad_stats"]["width"] for c in cells]))
            med_h = float(np.median([c["quad_stats"]["height"] for c in cells]))
            for c in cells:
                if (c["quad_stats"]["width"] < 0.5 * med_w
                        or c["quad_stats"]["height"] < 0.5 * med_h):
                    c["sliver"] = True
                    c["framing_complete"] = False
                    c["complete"] = False
                    if isinstance(c.get("cut"), dict):
                        c["cut"]["status"] = "reject_sliver"
                        c["cut"]["ok"] = False
                        c["cut"]["reason"] = "cell far below nominal tile size"
        contact = ""
        if a.contact and items:
            contact = contact_sheet(items, a.contact, cols=min(4, len(items)))
        out_json = os.path.join(a.outdir, "cells.json")
        with open(out_json, "w", encoding="utf-8") as fh:
            json.dump({"n_v": len(vs), "n_h": len(hs), "cells": cells, "contact": contact},
                      fh, ensure_ascii=False, indent=1)
        print(json.dumps({"n_v": len(vs), "n_h": len(hs), "n_cells": len(cells),
                          "outdir": os.path.abspath(a.outdir), "contact": contact,
                          "cells_json": out_json}, ensure_ascii=False))
        return 0

    if a.cmd == "crop":
        im = load_rgb(a.img)
        box = tuple(int(float(v)) for v in a.box.replace(";", ",").split(","))
        im = im.crop(box)
        print(json.dumps({"out": preview(im, a.out, a.max), "size": im.size}))
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
