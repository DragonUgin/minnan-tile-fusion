#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cut/margin metrics for one tile crop.

Policy (2026-11-11):
  - inward cut (crop edge inside the tile) : 0 tolerance -> reject
  - outward margin (crop edge outside tile): <= margin_limit (default 5% of
    the corresponding tile side) -> complete
  - more than margin_limit -> over_margin (trim before delivery)

All geometry is in pixel coordinates, quad order TL,TR,BR,BL.
"""
from __future__ import annotations

import numpy as np


def area(poly) -> float:
    p = np.asarray(poly, dtype=np.float64)
    if len(p) < 3:
        return 0.0
    return abs(float(np.dot(p[:, 0], np.roll(p[:, 1], -1)) -
                     np.dot(p[:, 1], np.roll(p[:, 0], -1)))) / 2.0


def clip_convex(subject, clip):
    """Sutherland-Hodgman: clip a convex subject polygon by a convex clip polygon."""
    out = [tuple(map(float, p)) for p in subject]
    clip = [tuple(map(float, p)) for p in clip]
    # orientation of clip
    a = area(clip)
    signed = sum(clip[i][0] * clip[(i + 1) % len(clip)][1] -
                 clip[(i + 1) % len(clip)][0] * clip[i][1] for i in range(len(clip)))
    ccw = signed > 0

    def inside(p, a, b):
        cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
        return cross >= 0 if ccw else cross <= 0

    def intersect(p1, p2, a, b):
        x1, y1 = p1
        x2, y2 = p2
        x3, y3 = a
        x4, y4 = b
        den = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
        if abs(den) < 1e-12:
            return p2
        t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / den
        return (x1 + t * (x2 - x1), y1 + t * (y2 - y1))

    for i in range(len(clip)):
        a, b = clip[i], clip[(i + 1) % len(clip)]
        if not out:
            break
        new = []
        for j in range(len(out)):
            cur, prev = out[j], out[j - 1]
            if inside(cur, a, b):
                if not inside(prev, a, b):
                    new.append(intersect(prev, cur, a, b))
                new.append(cur)
            elif inside(prev, a, b):
                new.append(intersect(prev, cur, a, b))
        out = new
    return out


def expand_quad(quad, frac: float):
    """Offset every side outward by frac * side_length (frac<0 = inward).

    This is a true polygon offset, not a scale about the centroid: a 5% pad
    moves each edge 5% of that edge's length, which matches the acceptance
    rule "outward margin <= 5% per side".
    """
    q = np.asarray(quad, dtype=np.float64)
    center = q.mean(axis=0)
    n = len(q)
    lines = []
    for i in range(n):
        p, r = q[i], q[(i + 1) % n]
        e = r - p
        L = float(np.linalg.norm(e)) or 1.0
        nrm = np.array([-e[1], e[0]]) / L
        if np.dot(nrm, (p + r) / 2.0 - center) < 0:
            nrm = -nrm  # outward
        lines.append((p + nrm * frac * L, e / L))  # point on offset line, line direction
    out = []
    for i in range(n):
        p1, d1 = lines[(i - 1) % n]
        p2, d2 = lines[i]
        den = d1[0] * d2[1] - d1[1] * d2[0]
        if abs(den) < 1e-12:
            out.append([float((p1[0] + p2[0]) / 2.0), float((p1[1] + p2[1]) / 2.0)])
            continue
        t = ((p2[0] - p1[0]) * d2[1] - (p2[1] - p1[1]) * d2[0]) / den
        out.append([float(p1[0] + t * d1[0]), float(p1[1] + t * d1[1])])
    return out


def side_offsets(tile, crop):
    """Per-side signed offsets, normalised by the tile side length.

    positive = crop edge lies inside the tile (inward cut)
    negative = crop edge lies outside the tile (outward margin)
    """
    t = np.asarray(tile, dtype=np.float64)
    c = np.asarray(crop, dtype=np.float64)
    center = t.mean(axis=0)
    inward = 0.0
    outward = 0.0
    per_side = []
    for i in range(4):
        p, q = t[i], t[(i + 1) % 4]
        e = q - p
        L = float(np.linalg.norm(e)) or 1.0
        n = np.array([-e[1], e[0]]) / L
        if np.dot(center - p, n) < 0:
            n = -n  # inward normal
        ds = [float(np.dot(c[i] - p, n)), float(np.dot(c[(i + 1) % 4] - p, n))]
        side_in = max(0.0, max(ds)) / L
        side_out = max(0.0, -min(ds)) / L
        inward = max(inward, side_in)
        outward = max(outward, side_out)
        per_side.append({"inward": round(side_in, 4), "outward": round(side_out, 4)})
    return {"inward": inward, "outward": outward, "sides": per_side}


def evaluate(tile, crop, image_size=None, margin_limit: float = 0.05):
    """Return a manifest-friendly cut verdict for one tile crop."""
    t = np.asarray(tile, dtype=np.float64)
    c = np.asarray(crop, dtype=np.float64)
    tile_area = area(t)
    so = side_offsets(t, c)
    visible = 1.0
    if image_size:
        W, H = float(image_size[0]), float(image_size[1])
        inter = clip_convex(t, [(0, 0), (W, 0), (W, H), (0, H)])
        visible = area(inter) / tile_area if tile_area > 0 else 0.0
    if so["inward"] > 1e-4:
        status = "reject_inward"
    elif visible < 0.999:
        status = "reject_frame"
    elif so["outward"] > margin_limit + 1e-9:
        status = "over_margin"
    else:
        status = "complete"
    return {
        "status": status,
        "inward_cut": round(so["inward"], 4),
        "outward_margin": round(so["outward"], 4),
        "margin_limit": margin_limit,
        "visible_frac": round(float(visible), 4),
        "sides": so["sides"],
        "ok": status == "complete",
    }
