#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Xiamen red-frame truths: the .png has a red frame on the brick seam.

Truth = red-pixel bounding box (inset 3 px to drop the line itself).
Run:  python tests/eval_xiamen.py [--samples 1]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "client"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import seams as S  # noqa: E402
import vlm_locate  # noqa: E402

DIR = (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
       r"\01_10-18_鼓浪屿\03_内厝澳路57-3")


def red_quad(png: str, inset: int = 3):
    im = np.array(Image.open(png).convert("RGB"))
    r, g, b = im[:, :, 0], im[:, :, 1], im[:, :, 2]
    ys, xs = np.where((r > 170) & (g < 100) & (b < 100))
    if len(xs) == 0:
        return None
    h, w = im.shape[:2]
    x0, y0 = max(0, int(xs.min()) + inset), max(0, int(ys.min()) + inset)
    x1, y1 = min(w - 1, int(xs.max()) - inset), min(h - 1, int(ys.max()) - inset)
    if x1 - x0 < 40 or y1 - y0 < 40:
        return None
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=1)
    a = ap.parse_args()
    pngs = sorted(f for f in os.listdir(DIR) if f.lower().endswith(".png"))
    rows = []
    for fn in pngs:
        orig = os.path.join(DIR, os.path.splitext(fn)[0] + ".jpg")
        ann = os.path.join(DIR, fn)
        if not os.path.exists(orig):
            continue
        truth = red_quad(ann)
        if truth is None:
            print(f"{fn:>28}  NO RED FRAME")
            continue
        try:
            loc = vlm_locate.locate(orig, samples=a.samples)
            quad = loc.get("snapped_quad") or loc["quad"]
            iou = float(S.quad_iou(truth, quad))
            status = "one_shot" if iou >= 0.90 else ("micro" if iou >= 0.75 else "fail")
            rows.append({"name": os.path.splitext(fn)[0], "snap_iou": round(iou, 4),
                         "status": status, "truth": truth, "quad": quad,
                         "select_key": loc.get("select_key"),
                         "n_candidates": len(loc.get("candidates", [])),
                         "note": loc.get("note", "")})
            print(f"{fn:>28}  iou={iou:.3f}  {status}")
        except Exception as e:  # noqa: BLE001
            rows.append({"name": fn, "error": str(e)[:200]})
            print(f"{fn:>28}  ERROR {str(e)[:120]}")
    out = os.path.join(ROOT, "out", "xiamen")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("status") == "one_shot")
    mic = sum(1 for r in rows if r.get("status") == "micro")
    print(f"xiamen: one_shot {ok}/{len(rows)}  micro {mic}  fail {len(rows)-ok-mic}")


if __name__ == "__main__":
    main()
