#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""locate.py - find where a manually pre-cropped reference sits inside the original photo.

Used to turn the team's manual pre-crops into ground-truth boxes for evaluation.
Normalized cross-correlation, FFT based, multi-scale. numpy + Pillow only.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys

import numpy as np
from PIL import Image, ImageOps


def load_gray(path: str, max_side: int | None = None) -> np.ndarray:
    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    return 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]


def box_sum(a: np.ndarray, h: int, w: int) -> np.ndarray:
    """Sum over every h x w window, shape (H-h+1, W-w+1)."""
    c = np.cumsum(np.cumsum(a, axis=0), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    return c[h:, w:] - c[:-h, w:] - c[h:, :-w] + c[:-h, :-w]


def ncc_map(image: np.ndarray, templ: np.ndarray) -> np.ndarray:
    """Normalized cross-correlation of templ over image (valid region)."""
    h, w = templ.shape
    H, W = image.shape
    if h > H or w > W:
        raise ValueError("template larger than image")
    t = templ - templ.mean()
    t2 = float((t * t).sum())
    if t2 <= 1e-9:
        raise ValueError("template has no variance")

    # numerator: correlation via FFT
    fi = np.fft.rfft2(image, s=(H, W))
    ft = np.fft.rfft2(t, s=(H, W))
    corr = np.fft.irfft2(fi * np.conj(ft), s=(H, W))
    num = corr[: H - h + 1, : W - w + 1]

    s1 = box_sum(image, h, w)
    s2 = box_sum(image * image, h, w)
    n = h * w
    var = np.maximum(s2 - s1 * s1 / n, 1e-9)
    return num / np.sqrt(var * t2)


def locate(orig_path: str, ref_path: str, work: int = 900, scales=None) -> dict:
    """Return best (x, y, scale) of ref inside orig, coordinates in original pixels."""
    o_full = Image.open(orig_path)
    o_full = ImageOps.exif_transpose(o_full).convert("RGB")
    W, H = o_full.size
    f = work / max(W, H)
    small = o_full.resize((max(1, round(W * f)), max(1, round(H * f))), Image.LANCZOS)
    img = np.asarray(small, dtype=np.float32) / 255.0
    img = 0.299 * img[..., 0] + 0.587 * img[..., 1] + 0.114 * img[..., 2]

    ref_full = Image.open(ref_path)
    ref_full = ImageOps.exif_transpose(ref_full).convert("RGB")
    rw, rh = ref_full.size

    if scales is None:
        scales = np.arange(0.90, 1.101, 0.02)
    best = None
    for k in scales:
        tw = max(8, round(rw * f * k))
        th = max(8, round(rh * f * k))
        if tw >= img.shape[1] or th >= img.shape[0]:
            continue
        t = np.asarray(ref_full.resize((tw, th), Image.LANCZOS), dtype=np.float32) / 255.0
        t = 0.299 * t[..., 0] + 0.587 * t[..., 1] + 0.114 * t[..., 2]
        try:
            m = ncc_map(img, t)
        except ValueError:
            continue
        idx = int(np.argmax(m))
        y, x = divmod(idx, m.shape[1])
        score = float(m[y, x])
        if best is None or score > best["score"]:
            best = {
                "score": round(score, 5),
                "scale": round(float(k), 4),
                "box_small": [int(x), int(y), int(x + tw), int(y + th)],
            }
    if best is None:
        raise SystemExit("no scale fits")
    x0, y0, x1, y1 = best["box_small"]
    box = [round(x0 / f), round(y0 / f), round(x1 / f), round(y1 / f)]
    return {"score": best["score"], "scale": best["scale"], "box": box,
            "orig": [W, H], "ref": [rw, rh]}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("orig")
    ap.add_argument("ref")
    ap.add_argument("--work", type=int, default=900)
    a = ap.parse_args(argv)
    print(json.dumps(locate(a.orig, a.ref, a.work), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
