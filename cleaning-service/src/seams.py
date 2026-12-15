#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""seams.py - snap coarse seam lines onto the actual mortar lines in a photo.

The idea: a VLM can say *roughly* where a seam is (semantic), but not to the pixel.
This module takes that rough line and locks it onto the strongest linear intensity
ridge nearby, using robust line fitting across many stations along the seam.

numpy + Pillow only.
"""
from __future__ import annotations

import json
from typing import List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageOps


# --------------------------------------------------------------------------
# image helpers
# --------------------------------------------------------------------------
def load_gray(path: str, max_side: int | None = None) -> np.ndarray:
    im = Image.open(path)
    im = ImageOps.exif_transpose(im).convert("RGB")
    if max_side and max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    return (0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]).astype(np.float32)


def bilinear(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    h, w = arr.shape[:2]
    x = np.clip(xs, 0, w - 1.001)
    y = np.clip(ys, 0, h - 1.001)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    a00 = arr[y0, x0]
    a01 = arr[y0, x0 + 1]
    a10 = arr[y0 + 1, x0]
    a11 = arr[y0 + 1, x0 + 1]
    return (a00 * (1 - fx) * (1 - fy) + a01 * fx * (1 - fy)
            + a10 * (1 - fx) * fy + a11 * fx * fy)


def smooth1d(v: np.ndarray, sigma: float) -> np.ndarray:
    r = max(1, int(round(3 * sigma)))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
    k /= k.sum()
    return np.convolve(v, k, mode="same")


# --------------------------------------------------------------------------
# line geometry
# --------------------------------------------------------------------------
def unit(v: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(v)
    return v / n if n > 1e-9 else v


def line_from_two(p1: Sequence[float], p2: Sequence[float]) -> Tuple[np.ndarray, np.ndarray]:
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    d = unit(p2 - p1)
    n = np.array([-d[1], d[0]])
    return p1, d


def intersect(l1: Tuple[np.ndarray, np.ndarray], l2: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    (p1, d1), (p2, d2) = l1, l2
    # p1 + t d1 = p2 + s d2
    A = np.array([[d1[0], -d2[0]], [d1[1], -d2[1]]])
    b = p2 - p1
    t, _ = np.linalg.solve(A, b)
    return p1 + t * d1


def fit_line_tls(pts: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Total least squares line through points -> (centroid, direction)."""
    c = pts.mean(axis=0)
    u, s, vt = np.linalg.svd(pts - c)
    return c, unit(vt[0])


def point_line_dist(pts: np.ndarray, line: Tuple[np.ndarray, np.ndarray]) -> np.ndarray:
    p0, d = line
    n = np.array([-d[1], d[0]])
    return np.abs((pts - p0) @ n)


# --------------------------------------------------------------------------
# seam snapping
# --------------------------------------------------------------------------
def sample_profile(gray: np.ndarray, p1: np.ndarray, d: np.ndarray, t: float,
                   offsets: np.ndarray) -> np.ndarray:
    base = p1 + t * d
    n = np.array([-d[1], d[0]])
    pts = base[None, :] + offsets[:, None] * n[None, :]
    return bilinear(gray, pts[:, 0], pts[:, 1])


def estimate_polarity(gray, p1, d, length, radius):
    ts = np.linspace(0.35, 0.65, 12) * length
    n = np.array([-d[1], d[0]])
    mid = np.array([sample_profile(gray, p1, d, t, np.array([0.0]))[0] for t in ts])
    side = np.array([sample_profile(gray, p1, d, t, np.array([-radius * 0.75, radius * 0.75])) for t in ts])
    return 1.0 if np.median(mid) >= np.median(side) else -1.0


def snap_line(gray: np.ndarray, p1: Sequence[float], p2: Sequence[float], *,
              radius: float = 45.0, stations: int = 80, sigma: float = 2.0,
              polarity: float | None = None, min_quality: float = 1.5,
              iterations: int = 3) -> dict:
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    length = float(np.linalg.norm(p2 - p1))
    if length < 20:
        raise ValueError("line too short")
    d = unit(p2 - p1)
    if polarity is None:
        polarity = estimate_polarity(gray, p1, d, length, radius)

    offsets = np.arange(-radius, radius + 0.5, 0.5)
    ts = np.linspace(0.05, 0.95, stations) * length
    cur = (p1.copy(), p2.copy())
    history = []
    for it in range(iterations):
        cp1, cp2 = cur
        cd = unit(cp2 - cp1)
        n = np.array([-cd[1], cd[0]])
        picked = []
        for t in ts:
            prof = sample_profile(gray, cp1, cd, t, offsets)
            prof = smooth1d(prof, sigma)
            score = polarity * prof
            i = int(np.argmax(score))
            # parabolic sub-pixel refinement
            if 0 < i < len(offsets) - 1:
                y0, y1, y2 = score[i - 1], score[i], score[i + 1]
                denom = (y0 - 2 * y1 + y2)
                delta = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-9 else 0.0
                delta = float(np.clip(delta, -1, 1))
            else:
                delta = 0.0
            off = offsets[i] + delta * 0.5
            med = np.median(score)
            mad = np.median(np.abs(score - med)) + 1e-6
            q = (score[i] - med) / mad
            if q >= min_quality and abs(off) <= radius * 0.98:
                picked.append((t, off, q))
        if len(picked) < max(8, stations // 6):
            break
        ts_arr = np.array([p[0] for p in picked])[:, None]
        offs = np.array([p[1] for p in picked])
        qs = np.array([p[2] for p in picked])
        # robust: start from weighted median, then trim by MAD of residuals
        base = cp1[None, :] + ts_arr * cd[None, :]
        pts = base + offs[:, None] * n[None, :]
        keep = np.ones(len(pts), dtype=bool)
        for _ in range(2):
            c, dd = fit_line_tls(pts[keep])
            resid = point_line_dist(pts, (c, dd))
            med = np.median(resid[keep])
            mad = np.median(np.abs(resid[keep] - med)) + 1e-6
            keep = resid <= med + 3.0 * max(mad, 0.6)
        if keep.sum() < 8:
            break
        c, dd = fit_line_tls(pts[keep])
        proj = (pts[keep] - c) @ dd
        new_p1 = c + dd * proj.min()
        new_p2 = c + dd * proj.max()
        cur = (new_p1, new_p2)
        history.append({
            "iter": it,
            "inliers": int(keep.sum()),
            "stations": int(len(pts)),
            "resid_med": round(float(np.median(resid[keep])), 2),
            "polarity": polarity,
        })
        # tighten search after first pass
        radius *= 0.55
        offsets = np.arange(-radius, radius + 0.5, 0.5)

    cp1, cp2 = cur
    cd = unit(cp2 - cp1)
    n = np.array([-cd[1], cd[0]])
    # final inlier stats
    return {
        "line": [[round(float(c), 2) for c in cp1], [round(float(c), 2) for c in cp2]],
        "direction": [round(float(c), 5) for c in cd],
        "length": round(float(np.linalg.norm(cp2 - cp1)), 2),
        "history": history,
        "polarity": polarity,
    }


def _seam_scores_for_angle(gray, c, dd, nn, ts, probes, half=3, gap=(7, 13)):
    """For one direction, return (n_offsets, n_stations) score matrix.

    Score at station = mean(gray within |d|<=half) - mean(gray within gap band),
    i.e. a matched filter for a bright ridge of width ~2*half.  Dark ridges use
    the negated profile.
    """
    base = c[None, :] + ts[:, None] * dd[None, :]
    pts = base[:, None, :] + probes[None, :, None] * nn[None, None, :]
    prof = bilinear(gray, pts[..., 0].ravel(), pts[..., 1].ravel()).reshape(len(ts), len(probes))
    # index of probe == 0
    zero = int(np.argmin(np.abs(probes)))
    step = probes[1] - probes[0]
    hin = max(1, int(round(half / step)))
    g0 = int(round(gap[0] / step))
    g1 = int(round(gap[1] / step))
    # cumulative sums along probe axis for sliding windows
    cs = np.cumsum(prof, axis=1)
    cs = np.pad(cs, ((0, 0), (1, 0)))
    n = prof.shape[1]
    # scores for every candidate center index j (must keep window inside [0,n))
    j0 = g1
    j1 = n - g1
    scores = np.empty((j1 - j0, len(ts)), dtype=np.float32)
    for idx, j in enumerate(range(j0, j1)):
        inside = (cs[:, j + hin + 1] - cs[:, j - hin]) / (2 * hin + 1)
        left = (cs[:, j - g0] - cs[:, j - g1]) / (g1 - g0)
        right = (cs[:, j + g1 + 1] - cs[:, j + g0 + 1]) / (g1 - g0)
        scores[idx] = inside - 0.5 * (left + right)
    centers = probes[j0:j1]
    return scores, centers


def snap_line_global(gray: np.ndarray, p1: Sequence[float], p2: Sequence[float], *,
                     radius: float = 60.0, angle_deg: float = 3.0,
                     stations: int = 160, polarity: float | None = None,
                     trim: float = 0.2) -> dict:
    """Global (offset, angle) search for the strongest coherent bright/dark ridge.

    More stable than per-station snapping: the whole line must agree.
    """
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    L = float(np.linalg.norm(p2 - p1))
    d = unit(p2 - p1)
    if polarity is None:
        polarity = estimate_polarity(gray, p1, d, L, radius)
    probes = np.arange(-(radius + 16), radius + 16 + 0.5, 1.0)
    ts = np.linspace(0.04, 0.96, stations) * L

    def eval_angle(deg):
        th = np.deg2rad(deg)
        dd = np.array([d[0] * np.cos(th) - d[1] * np.sin(th),
                       d[0] * np.sin(th) + d[1] * np.cos(th)])
        nn = np.array([-dd[1], dd[0]])
        c = (p1 + p2) / 2.0
        sc, centers = _seam_scores_for_angle(gray, c, dd, nn, ts, probes)
        sc = polarity * sc
        # trimmed mean over stations (drop the worst `trim` fraction)
        k = max(1, int(len(ts) * trim))
        part = np.partition(sc, k, axis=1)[:, k:]
        line_score = part.mean(axis=1)
        j = int(np.argmax(line_score))
        return float(line_score[j]), float(centers[j]), deg, dd, nn, sc[j], centers, line_score

    best = None
    for deg in np.arange(-angle_deg, angle_deg + 1e-9, 0.5):
        r = eval_angle(float(deg))
        if best is None or r[0] > best[0]:
            best = r
    # refine angle
    deg0 = best[2]
    for deg in np.arange(deg0 - 0.5, deg0 + 0.5 + 1e-9, 0.1):
        r = eval_angle(float(deg))
        if r[0] > best[0]:
            best = r
    score, off, deg, dd, nn, st_scores, centers, line_score = best

    c = (p1 + p2) / 2.0 + off * nn
    new_p1 = c - dd * (L / 2)
    new_p2 = c + dd * (L / 2)
    # coherence: fraction of stations above 40% of peak station score
    peak = float(np.max(np.abs(st_scores))) + 1e-9
    coherence = float((np.abs(st_scores) > 0.4 * peak).mean())
    # run the per-station refiner seeded by this line, for sub-pixel polish
    try:
        fine = snap_line(gray, new_p1, new_p2, radius=12, stations=min(stations, 100),
                         polarity=polarity, iterations=2)
    except ValueError:
        fine = {"line": [new_p1.tolist(), new_p2.tolist()], "history": []}
    return {
        "line": fine["line"],
        "coarse_line": [[round(float(v), 2) for v in new_p1], [round(float(v), 2) for v in new_p2]],
        "offset": round(off, 2),
        "angle_deg": round(deg, 3),
        "score": round(score, 4),
        "coherence": round(coherence, 3),
        "polarity": polarity,
        "length": round(L, 1),
    }


def gradient_maps(gray: np.ndarray):
    g = gray.astype(np.float32)
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = (g[:, 2:] - g[:, :-2]) / 2.0
    gy[1:-1, :] = (g[2:, :] - g[:-2, :]) / 2.0
    return gx, gy


def snap_line_grad(gx: np.ndarray, gy: np.ndarray, p1, p2, *, radius: float = 40.0,
                   angle_deg: float = 2.0, stations: int = 140, trim: float = 0.25) -> dict:
    """Snap a coarse line onto the strongest straight gradient ridge nearby.

    Score = trimmed mean of |dI/dn| along the whole line.  Long straight seams
    beat short pattern edges, which is what the old per-station method missed.
    """
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    L = float(np.linalg.norm(p2 - p1))
    d = unit(p2 - p1)
    probes = np.arange(-radius, radius + 0.5, 1.0)
    ts = np.linspace(0.05, 0.95, stations) * L
    c = (p1 + p2) / 2.0

    def eval_angle(deg):
        th = np.deg2rad(deg)
        dd = np.array([d[0] * np.cos(th) - d[1] * np.sin(th),
                       d[0] * np.sin(th) + d[1] * np.cos(th)])
        nn = np.array([-dd[1], dd[0]])
        base = c[None, :] + ts[:, None] * dd[None, :]
        pts = base[:, None, :] + probes[None, :, None] * nn[None, None, :]
        sx = pts[..., 0].ravel()
        sy = pts[..., 1].ravel()
        gx_s = bilinear(gx, sx, sy).reshape(len(ts), len(probes))
        gy_s = bilinear(gy, sx, sy).reshape(len(ts), len(probes))
        resp = np.abs(gx_s * nn[0] + gy_s * nn[1])
        # remove stations where the line leaves the image (sampled clamped to edge)
        valid = ((sx.reshape(len(ts), len(probes)) > 0) &
                 (sx.reshape(len(ts), len(probes)) < gx.shape[1] - 1) &
                 (sy.reshape(len(ts), len(probes)) > 0) &
                 (sy.reshape(len(ts), len(probes)) < gx.shape[0] - 1)).mean(axis=0)
        scores = []
        for k in range(len(probes)):
            v = resp[:, k]
            kk = max(1, int(len(ts) * trim))
            part = np.partition(v, kk)[kk:]
            scores.append(part.mean())
        scores = np.array(scores)
        j = int(np.argmax(scores))
        return float(scores[j]), float(probes[j]), float(deg), dd, nn, scores[j]

    best = None
    for deg in np.arange(-angle_deg, angle_deg + 1e-9, 0.25):
        r = eval_angle(float(deg))
        if best is None or r[0] > best[0]:
            best = r
    # refine around best
    deg0 = best[2]
    for deg in np.arange(deg0 - 0.25, deg0 + 0.25 + 1e-9, 0.05):
        r = eval_angle(float(deg))
        if r[0] > best[0]:
            best = r
    score, off, deg, dd, nn, _ = best
    # sub-pixel offset: parabolic on score-vs-offset around best
    cc = c + off * nn
    return {
        "line": [[round(float(v), 2) for v in (cc - dd * L / 2)],
                 [round(float(v), 2) for v in (cc + dd * L / 2)]],
        "offset": round(off, 2),
        "angle_deg": round(deg, 3),
        "score": round(float(score), 5),
        "length": round(L, 1),
    }


def snap_quad_grad(gx, gy, quad, **kw) -> dict:
    q = np.asarray(quad, dtype=np.float64)
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    snapped = []
    for a, b in edges:
        try:
            r = snap_line_grad(gx, gy, q[a], q[b], **kw)
        except ValueError as e:
            r = {"line": [list(q[a]), list(q[b])], "error": str(e)}
        snapped.append(r)
    lines = [(np.array(r["line"][0]), unit(np.array(r["line"][1]) - np.array(r["line"][0])))
             for r in snapped]
    corners = []
    for i in range(4):
        try:
            corners.append(intersect(lines[(i - 1) % 4], lines[i]))
        except np.linalg.LinAlgError:
            corners.append(q[i])
    return {"quad": [[round(float(c), 2) for c in p] for p in corners], "edges": snapped}


def face_line(gx: np.ndarray, gy: np.ndarray, p1, p2, *, inward: np.ndarray | None = None,
              max_depth: float = 55.0, stations: int = 160, smooth_sigma: float = 1.5,
              min_grad: float = 0.012) -> dict:
    """Find the inner edge of the grout (the brick face boundary).

    Walks inward from the seam centre and takes the first strong gradient ridge.
    A straight line is fitted to the hits with outlier trimming, so a chipped or
    worn stretch is bridged instead of followed.
    """
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    L = float(np.linalg.norm(p2 - p1))
    d = unit(p2 - p1)
    if inward is None:
        inward = np.array([-d[1], d[0]])
    n = unit(np.asarray(inward, dtype=np.float64))
    ts = np.linspace(0.04, 0.96, stations) * L
    depths = np.arange(1.0, max_depth + 1.0, 1.0)
    base = p1[None, :] + ts[:, None] * d[None, :]
    pts = base[:, None, :] + depths[None, :, None] * n[None, None, :]
    gxs = bilinear(gx, pts[..., 0].ravel(), pts[..., 1].ravel()).reshape(len(ts), len(depths))
    gys = bilinear(gy, pts[..., 0].ravel(), pts[..., 1].ravel()).reshape(len(ts), len(depths))
    resp = np.abs(gxs * n[0] + gys * n[1])

    hits = []
    quals = []
    for i in range(len(ts)):
        prof = smooth1d(resp[i], smooth_sigma)
        mx = float(prof.max())
        if mx < min_grad:
            continue
        # first local maximum above 45% of the profile max -> inner grout boundary
        th = max(min_grad, 0.45 * mx)
        idx = None
        for j in range(1, len(prof) - 1):
            if prof[j] >= th and prof[j] >= prof[j - 1] and prof[j] >= prof[j + 1]:
                idx = j
                break
        if idx is None:
            continue
        # parabolic sub-pixel
        if 0 < idx < len(prof) - 1:
            y0, y1, y2 = prof[idx - 1], prof[idx], prof[idx + 1]
            den = y0 - 2 * y1 + y2
            delta = 0.5 * (y0 - y2) / den if abs(den) > 1e-9 else 0.0
        else:
            delta = 0.0
        off = depths[idx] + float(np.clip(delta, -1, 1))
        hits.append(base[i] + off * n)
        quals.append(float(prof[idx]))

    if len(hits) < max(12, stations // 6):
        return {"ok": False, "reason": "too_few_hits", "n_hits": len(hits),
                "line": [p1.tolist(), p2.tolist()], "offset": None}

    pts_arr = np.asarray(hits, dtype=np.float64)
    keep = np.ones(len(pts_arr), dtype=bool)
    for _ in range(3):
        c, dd = fit_line_tls(pts_arr[keep])
        resid = point_line_dist(pts_arr, (c, dd))
        med = np.median(resid[keep])
        mad = np.median(np.abs(resid[keep] - med)) + 1e-6
        keep = resid <= med + 2.5 * max(mad, 0.7)
        if keep.sum() < 12:
            break
    if keep.sum() < max(12, stations // 6):
        return {"ok": False, "reason": "unstable", "n_hits": len(hits),
                "line": [p1.tolist(), p2.tolist()], "offset": None}

    c, dd = fit_line_tls(pts_arr[keep])
    proj = (pts_arr[keep] - c) @ dd
    q1 = c + dd * proj.min()
    q2 = c + dd * proj.max()
    offsets = (pts_arr[keep] - (c[None, :])) @ n
    return {
        "ok": True,
        "line": [[round(float(v), 2) for v in q1], [round(float(v), 2) for v in q2]],
        "offset": round(float(np.median(offsets)), 2),
        "offset_std": round(float(np.std(offsets)), 2),
        "n_hits": int(len(hits)),
        "n_inliers": int(keep.sum()),
        "inlier_ratio": round(float(keep.sum() / len(hits)), 3),
        "grad": round(float(np.median([quals[i] for i in np.where(keep)[0]])), 5),
    }


def face_quad(gx, gy, quad, *, max_depth: float = 55.0, **kw) -> dict:
    """Move each edge of a seam quad onto the brick face boundary (inner grout edge)."""
    q = np.asarray(quad, dtype=np.float64)
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    results = []
    for a, b in edges:
        d = unit(q[b] - q[a])
        inward = np.array([-d[1], d[0]])   # clockwise quad -> interior
        r = face_line(gx, gy, q[a], q[b], inward=inward, max_depth=max_depth, **kw)
        results.append(r)
    good = [r for r in results if r["ok"]]
    fallback = float(np.median([r["offset"] for r in good])) if good else max_depth * 0.25
    lines = []
    for a, b in edges:
        r = results[edges.index((a, b))]
        if r["ok"]:
            lines.append((np.array(r["line"][0]), unit(np.array(r["line"][1]) - np.array(r["line"][0]))))
        else:
            d = unit(q[b] - q[a])
            inward = np.array([-d[1], d[0]])
            p = q[a] + fallback * inward
            lines.append((p, d))
    corners = []
    for i in range(4):
        try:
            corners.append(intersect(lines[(i - 1) % 4], lines[i]))
        except np.linalg.LinAlgError:
            corners.append(q[i])
    return {
        "quad": [[round(float(c), 2) for c in p] for p in corners],
        "edges": results,
        "fallback_offset": round(fallback, 2),
        "all_ok": all(r["ok"] for r in results),
    }


def edge_support(gx, gy, p1, p2, *, inward=None, stations: int = 120, band: float = 2.5,
                 thresh: float = 0.015) -> dict:
    """Fraction of the edge that sits on a real gradient ridge (0..1).

    Used as an acceptance gate: a quad that drifted off the brick edge has low
    support even when its geometry is a perfect rectangle.
    """
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    L = float(np.linalg.norm(p2 - p1))
    if L < 10:
        return {"support": 0.0, "score": 0.0, "n": 0}
    d = unit(p2 - p1)
    n = unit(np.asarray(inward, dtype=np.float64)) if inward is not None else np.array([-d[1], d[0]])
    ts = np.linspace(0.05, 0.95, stations) * L
    offs = np.arange(-band, band + 0.001, 0.5)
    base = p1[None, :] + ts[:, None] * d[None, :]
    pts = base[:, None, :] + offs[None, :, None] * n[None, None, :]
    gxs = bilinear(gx, pts[..., 0].ravel(), pts[..., 1].ravel()).reshape(len(ts), len(offs))
    gys = bilinear(gy, pts[..., 0].ravel(), pts[..., 1].ravel()).reshape(len(ts), len(offs))
    resp = np.abs(gxs * n[0] + gys * n[1]).max(axis=1)
    support = float((resp > thresh).mean())
    k = max(1, int(stations * 0.2))
    score = float(np.partition(resp, k)[k:].mean())
    return {"support": round(support, 3), "score": round(score, 5), "n": int(stations)}


def snap_quad_global(gray: np.ndarray, quad: Sequence[Sequence[float]], **kw) -> dict:
    """quad = TL, TR, BR, BL. Snap 4 edges globally, rebuild corners from intersections."""
    q = np.asarray(quad, dtype=np.float64)
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    snapped = []
    for a, b in edges:
        try:
            r = snap_line_global(gray, q[a], q[b], **kw)
        except ValueError as e:
            r = {"line": [list(q[a]), list(q[b])], "error": str(e)}
        snapped.append(r)
    lines = [(np.array(r["line"][0]), unit(np.array(r["line"][1]) - np.array(r["line"][0])))
             for r in snapped]
    corners = []
    for i in range(4):
        try:
            corners.append(intersect(lines[(i - 1) % 4], lines[i]))
        except np.linalg.LinAlgError:
            corners.append(q[i])
    return {
        "quad": [[round(float(c), 2) for c in p] for p in corners],
        "edges": snapped,
    }


def snap_quad(gray: np.ndarray, quad: Sequence[Sequence[float]], **kw) -> dict:
    """quad = TL, TR, BR, BL. Snap 4 edges, rebuild corners from intersections."""
    q = np.asarray(quad, dtype=np.float64)
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    snapped = []
    for a, b in edges:
        try:
            r = snap_line(gray, q[a], q[b], **kw)
        except ValueError as e:
            r = {"line": [list(q[a]), list(q[b])], "error": str(e), "history": []}
        snapped.append(r)
    lines = [(np.array(r["line"][0]), unit(np.array(r["line"][1]) - np.array(r["line"][0])))
             for r in snapped]
    corners = []
    for i in range(4):
        # corner i = intersection of edge (i-1 -> i) and edge (i -> i+1)
        try:
            corners.append(intersect(lines[(i - 1) % 4], lines[i]))
        except np.linalg.LinAlgError:
            corners.append(q[i])
    return {
        "quad": [[round(float(c), 2) for c in p] for p in corners],
        "edges": snapped,
    }


# --------------------------------------------------------------------------
# polygon metrics
# --------------------------------------------------------------------------
def polygon_area(poly: np.ndarray) -> float:
    x = poly[:, 0]
    y = poly[:, 1]
    return float(abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2)


def clip_polygon(subject: np.ndarray, clip: np.ndarray) -> np.ndarray:
    """Sutherland-Hodgman, both convex, same orientation assumed (CCW)."""
    out = [tuple(p) for p in subject]
    n = len(clip)
    for i in range(n):
        if not out:
            break
        a = clip[i]
        b = clip[(i + 1) % n]
        inp = out
        out = []

        def inside(p):
            return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) >= 0

        def inter(p, q):
            x1, y1 = p
            x2, y2 = q
            x3, y3 = a
            x4, y4 = b
            den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
            if abs(den) < 1e-12:
                return p
            t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
            return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

        for j in range(len(inp)):
            cur = inp[j]
            prev = inp[j - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(inter(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(inter(prev, cur))
    return np.asarray(out) if out else np.empty((0, 2))


def quad_iou(q1: Sequence[Sequence[float]], q2: Sequence[Sequence[float]]) -> float:
    a = np.asarray(q1, dtype=np.float64)
    b = np.asarray(q2, dtype=np.float64)
    # ensure same winding (CCW)
    def ccw(p):
        return p[:, 0] * np.roll(p[:, 1], -1) - p[:, 1] * np.roll(p[:, 0], -1) > 0
    if ccw(a).any() is False:
        a = a[::-1]
    if ccw(b).any() is False:
        b = b[::-1]
    inter = clip_polygon(a, b)
    if len(inter) < 3:
        return 0.0
    ai = polygon_area(inter)
    au = polygon_area(a) + polygon_area(b) - ai
    return float(ai / au) if au > 0 else 0.0


def json_default(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    return str(o)
