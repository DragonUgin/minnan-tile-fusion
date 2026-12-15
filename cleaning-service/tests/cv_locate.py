#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""5-fold cross-validation by photo (red-frame truths) on Xiamen 03+04.

05_安海路 is intentionally NOT touched (locked final holdout).

This is a FIXED-METHOD CV: prompts/selection are not retuned per fold, so it
measures stability/generalization of the current pipeline, not tuning gain.
Each fold is a round-robin slice within each location folder.
"""
from __future__ import annotations

import glob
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

DIRS = {
    "03_内厝澳路57-3": (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
                        r"\01_10-18_鼓浪屿\03_内厝澳路57-3"),
    "04_中华路57": (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
                    r"\01_10-18_鼓浪屿\04_中华路57"),
}
NFOLD = 5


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
    groups = {}
    for g, d in DIRS.items():
        items = []
        for png in sorted(glob.glob(os.path.join(d, "*.png"))):
            jpg = os.path.splitext(png)[0] + ".jpg"
            if not os.path.exists(jpg):
                continue
            q = red_quad(png)
            if q is None:
                continue
            items.append((os.path.basename(jpg), jpg, q))
        groups[g] = items
        print(g, len(items), "images")

    rows = []
    for g, items in groups.items():
        for i, (name, jpg, truth) in enumerate(items):
            fold = i % NFOLD
            try:
                loc = vlm_locate.locate(jpg, samples=1)
                quad = loc.get("snapped_quad") or loc["quad"]
                iou = float(S.quad_iou(truth, quad))
                status = "one_shot" if iou >= 0.90 else ("micro" if iou >= 0.75 else "fail")
                rows.append({"group": g, "fold": fold, "name": name,
                             "snap_iou": round(iou, 4), "status": status})
                print(f"{g[:2]} fold{fold} {name:>28} iou={iou:.3f} {status}")
            except Exception as e:  # noqa: BLE001
                rows.append({"group": g, "fold": fold, "name": name, "error": str(e)[:160]})
                print(f"{g[:2]} fold{fold} {name:>28} ERROR {str(e)[:100]}")

    out = os.path.join(ROOT, "out", "cv_locate")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)

    print("\n--- per fold ---")
    for f in range(NFOLD):
        rs = [r for r in rows if r.get("fold") == f and "snap_iou" in r]
        if not rs:
            continue
        one = sum(1 for r in rs if r["status"] == "one_shot")
        mic = sum(1 for r in rs if r["status"] == "micro")
        mean = sum(r["snap_iou"] for r in rs) / len(rs)
        print(f"fold {f}: n={len(rs)} one_shot={one}/{len(rs)} micro={mic} mean_iou={mean:.3f}")

    print("\n--- per location ---")
    for g in groups:
        rs = [r for r in rows if r.get("group") == g and "snap_iou" in r]
        one = sum(1 for r in rs if r["status"] == "one_shot")
        mic = sum(1 for r in rs if r["status"] == "micro")
        mean = sum(r["snap_iou"] for r in rs) / max(1, len(rs))
        print(f"{g}: n={len(rs)} one_shot={one} micro={mic} mean_iou={mean:.3f}")


if __name__ == "__main__":
    main()
