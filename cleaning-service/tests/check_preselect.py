#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Check a VLM preselect window against a manual pre-crop (truth).

Pass criteria for a PRESELECT window (not the final tight crop):
  1. all four truth corners are inside the window (small tolerance);
  2. window IoU with truth >= 0.85 (window is expected to be looser);
  3. window is not absurdly large (area <= 3x truth area).

Usage:
  python tests/check_preselect.py --window out/preselect_836_tool/window.json \
      --image 836.jpg --precrop 836.png
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402


def point_in_poly(pt, poly, tol=2.0):
    # ray casting + tolerance by checking a small neighbourhood
    x, y = pt
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if (y1 > y) != (y2 > y):
            xin = (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1
            if x < xin:
                inside = not inside
    if inside:
        return True
    # near-edge tolerance
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy + 1e-12)))
        d = ((x - (x1 + t * dx)) ** 2 + (y - (y1 + t * dy)) ** 2) ** 0.5
        if d <= tol:
            return True
    return False


def area(q):
    return abs(sum(q[i][0] * q[(i + 1) % 4][1] - q[(i + 1) % 4][0] * q[i][1]
                   for i in range(4))) / 2


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--precrop", required=True)
    a = ap.parse_args()
    with open(a.window, encoding="utf-8-sig") as fh:
        win = json.load(fh)
    q = [[float(p[0]), float(p[1])] for p in win["quad"]]
    b = locate.locate(a.image, a.precrop, work=800)["box"]
    truth = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
    corners_ok = all(point_in_poly(p, q) for p in truth)
    iou = float(S.quad_iou(truth, q))
    ratio = area(q) / max(area(truth), 1.0)
    ok = bool(corners_ok and iou >= 0.85 and ratio <= 3.0)
    print(json.dumps({"window": q, "truth": truth, "corners_inside": corners_ok,
                      "iou": round(iou, 4), "area_ratio": round(ratio, 2), "pass": ok},
                     ensure_ascii=False, indent=1))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
