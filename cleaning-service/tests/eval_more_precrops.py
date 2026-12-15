#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Expand high-quality coverage: every remaining manual pre-crop in 爸爸拍摄的素材.

Uses the pre-crop as the box (manual truth), runs /v1/clean, compares content.
"""
from __future__ import annotations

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
from batch_eval import MAT, image_path_from_url, post_rectify, shift_ncc  # noqa: E402


def P(*parts):
    return os.path.join(MAT, *parts)


PAIRS = []

# 831 wall: four manual crops of different tiles/rotations from the same photo
base831 = P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231738_831_1.jpg")
for k in (2, 3, 4):
    PAIRS.append((f"831_{k}", base831,
                  P("梧林古村落华侨书屋", "质量二", "人工预裁", f"微信图片_20261103231738_831_{k}.png")))

# 梧林 other walls, pre-crop filename matches original
for stem in ("微信图片_20261103231740_836_1", "微信图片_20261103231741_837_1",
             "微信图片_20261103231742_838_1", "微信图片_20261103231742_839_1"):
    PAIRS.append((stem.split("_")[-2], P("梧林古村落华侨书屋", "质量二", "未处理", stem + ".jpg"),
                  P("梧林古村落华侨书屋", "质量二", "人工预裁", stem + ".png")))


def main() -> None:
    out_dir = os.path.join(ROOT, "out", "more_precrops")
    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for name, orig, ref in PAIRS:
        if not (os.path.exists(orig) and os.path.exists(ref)):
            rows.append({"name": name, "error": "missing file", "orig": orig, "ref": ref})
            print(name, "MISSING")
            continue
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        quad = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        r = post_rectify(orig, quad, "A")
        out_img = Image.open(image_path_from_url(r["image_url"]))
        ref_img = Image.open(ref).convert("RGB")
        s = float(shift_ncc(ref_img, out_img))
        iou = float(S.quad_iou(quad, r["quad"]))
        residue = (r.get("review") or {}).get("border_residue_mean")
        rows.append({"name": name, "locate": loc["score"], "out": [r["width"], r["height"]],
                     "shift_ncc": round(s, 4), "quad_iou": round(iou, 4), "residue": residue,
                     "status": r["status"], "upscaled": r["upscaled"], "job": r["job"],
                     "orig": orig, "ref": ref})
        print(f"{name:>8}  out={r['width']}x{r['height']}  shift={s:.3f}  iou={iou:.3f}  "
              f"resid={residue}  {r['status']}")
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    passed = sum(1 for r in rows if r.get("shift_ncc", 0) >= 0.70)
    print(f"content pass (shift>=0.70): {passed}/{len(rows)}")


if __name__ == "__main__":
    main()
