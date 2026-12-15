# -*- coding: utf-8 -*-
"""patterns.py - shallow pattern grouping for bricks on one wall.

Goal (per user): answer only "how many distinct patterns are on this surface,
and where is each one" - not "which design is it".

A brick can appear rotated or mirrored when the wall is laid out, so similarity
is the max over the 8 dihedral transforms.  Shape (grayscale) dominates; colour
is a weak tie-breaker because light/glaze changes colour but not identity.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from locate import ncc_map

N = 96  # descriptor canvas
CROP = 84  # central crop used for translation-tolerant matching


def _font(size: int):
    for name in ("arialbd.ttf", "arial.ttf", "segoeuib.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def descriptor(img: Image.Image) -> Dict[str, np.ndarray]:
    im = img.convert("RGB").resize((N, N), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    gray = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    g = gray - gray.mean()
    n = np.linalg.norm(g) + 1e-9
    g = g / n
    # coarse colour histogram (4x4x4), normalised
    q = np.clip((a * 3.999).astype(np.int32), 0, 3)
    idx = q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]
    hist = np.bincount(idx.ravel(), minlength=64).astype(np.float32)
    hist /= hist.sum() + 1e-9
    return {"gray": g, "hist": hist, "aspect": img.width / max(img.height, 1)}


def _transforms(g: np.ndarray) -> List[np.ndarray]:
    out = []
    for k in range(4):
        r = np.rot90(g, k)
        out.append(r)
        out.append(np.fliplr(r))
    return out


def similarity(d1: Dict[str, np.ndarray], d2: Dict[str, np.ndarray]) -> float:
    """Max dihedral + translation correlation of shape, plus a colour term.

    The translation search matters: two bricks of the same design may be shifted
    by a few percent because the seam grid is not pixel-perfect, and a plain
    pixel correlation would then score them as different.

    A 90-degree turn is only physically valid for a near-square brick; for a
    2:1 brick the wall cannot contain a quarter-turned copy, so only 0/180 and
    their mirrors are considered.
    """
    g1 = d1["gray"]
    g2 = d2["gray"]
    square = (0.9 <= d1.get("aspect", 1.0) <= 1.1) and (0.9 <= d2.get("aspect", 1.0) <= 1.1)
    rots = range(4) if square else (0, 2)
    c = (N - CROP) // 2
    best = -1.0
    for k in rots:
        r = np.rot90(g1, k)
        for t in (r, np.fliplr(r)):
            tpl = t[c:c + CROP, c:c + CROP]
            if float(tpl.var()) < 1e-8:
                continue
            m = ncc_map(g2, tpl)
            best = max(best, float(m.max()))
    hist = float(np.minimum(d1["hist"], d2["hist"]).sum())
    return float(0.88 * max(best, -1.0) + 0.12 * hist)


def cluster(descs: Sequence[Dict[str, np.ndarray]], threshold: float = 0.78) -> List[int]:
    n = len(descs)
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    sims = np.eye(n)
    for i in range(n):
        for j in range(i + 1, n):
            s = similarity(descs[i], descs[j])
            sims[i, j] = sims[j, i] = s
            if s >= threshold:
                union(i, j)
    roots = [find(i) for i in range(n)]
    # renumber by first appearance
    order = {}
    labels = []
    for r in roots:
        if r not in order:
            order[r] = len(order)
        labels.append(order[r])
    return labels, sims


def group_cells(cell_records: List[dict], threshold: float = 0.78) -> dict:
    descs = []
    imgs = []
    for c in cell_records:
        im = Image.open(c["file"]).convert("RGB")
        imgs.append(im)
        descs.append(descriptor(im))
    labels, sims = cluster(descs, threshold)
    groups = {}
    for c, lab in zip(cell_records, labels):
        groups.setdefault(int(lab), []).append(c)
    out = []
    for gid, members in sorted(groups.items()):
        members = sorted(members, key=lambda c: (c["j"], c["i"]))
        rep = members[0]
        xs = [p[0] for m in members for p in m["quad"]]
        ys = [p[1] for m in members for p in m["quad"]]
        out.append({
            "group": gid,
            "count": len(members),
            "cells": [{"i": m["i"], "j": m["j"], "file": m["file"]} for m in members],
            "representative": rep["file"],
            "bbox": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
            "center": [round(sum(xs) / (4 * len(members)), 1), round(sum(ys) / (4 * len(members)), 1)],
        })
    return {"n_kinds": len(out), "n_cells": len(cell_records), "threshold": threshold,
            "groups": out, "labels": [int(v) for v in labels],
            "similarity": [[round(float(v), 3) for v in row] for row in sims]}


def regroup(cell_records: List[dict], labels: List[int]) -> List[dict]:
    """Rebuild group records after labels have been merged (e.g. by motif block)."""
    groups = {}
    for c, lab in zip(cell_records, labels):
        groups.setdefault(int(lab), []).append(c)
    out = []
    for gid, members in sorted(groups.items()):
        members = sorted(members, key=lambda c: (c["j"], c["i"]))
        xs = [p[0] for m in members for p in m["quad"]]
        ys = [p[1] for m in members for p in m["quad"]]
        out.append({
            "group": gid,
            "count": len(members),
            "cells": [{"i": m["i"], "j": m["j"], "file": m["file"]} for m in members],
            "representative": members[0]["file"],
            "bbox": [round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
            "center": [round(sum(xs) / (4 * len(members)), 1), round(sum(ys) / (4 * len(members)), 1)],
        })
    return out


def group_overlay(image_path: str, cell_records: List[dict], labels: List[int],
                  out_path: str, max_side: int = 1500,
                  partial: List[dict] | None = None) -> str:
    """Draw group-coloured cell outlines + tags onto a downscaled copy of the source."""
    im = Image.open(image_path).convert("RGB")
    W0, H0 = im.size
    scale = max_side / max(im.size)
    if scale < 1:
        im = im.resize((round(im.width * scale), round(im.height * scale)), Image.LANCZOS)
    d = ImageDraw.Draw(im)
    colors = [(255, 40, 40), (0, 160, 255), (0, 200, 90), (255, 170, 0), (200, 0, 255), (0, 230, 230)]
    lw = max(3, min(im.size) // 220)
    f = _font(max(16, min(im.size) // 38))
    for c, lab in zip(cell_records, labels):
        pts = [(p[0] * im.width / W0, p[1] * im.height / H0) for p in c["quad"]]
        col = colors[lab % len(colors)]
        d.polygon(pts, outline=col, width=lw)
        cx = sum(p[0] for p in pts) / 4
        cy = sum(p[1] for p in pts) / 4
        tag = f"g{lab} i{c['i']}j{c['j']}"
        d.text((cx, cy), tag, font=f, fill=(255, 255, 255), anchor="mm",
               stroke_width=3, stroke_fill=(0, 0, 0))
    for c in (partial or []):
        pts = [(p[0] * im.width / W0, p[1] * im.height / H0) for p in c["quad"]]
        d.polygon(pts, outline=(150, 150, 150), width=max(2, lw - 1))
        d.text((pts[0][0] + 3, pts[0][1] + 3), f"partial i{c['i']}j{c['j']}",
               font=_font(max(12, min(im.size) // 50)), fill=(220, 220, 220),
               stroke_width=2, stroke_fill=(0, 0, 0))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    im.save(out_path, quality=92)
    return out_path


def group_contact(groups: List[dict], out_path: str, thumb: int = 320) -> str:
    n = len(groups)
    pad = 10
    W = n * (thumb + pad) + pad
    H = thumb + 46 + pad * 2
    sheet = Image.new("RGB", (W, H), (248, 248, 248))
    d = ImageDraw.Draw(sheet)
    f = _font(18)
    for k, g in enumerate(groups):
        im = Image.open(g["representative"]).convert("RGB")
        im.thumbnail((thumb, thumb), Image.LANCZOS)
        x = pad + k * (thumb + pad)
        sheet.paste(im, (x + (thumb - im.width) // 2, pad + (thumb - im.height) // 2))
        d.text((x + 4, pad + thumb + 4), f"g{g['group']} ×{g['count']}", font=f, fill=(20, 20, 20))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    sheet.save(out_path)
    return out_path
