#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Validate the mother-agent path: HzClient.clean_single on all 20 manual truths.

This is deliberately separate from the HTTP batch tests: it exercises the
reference client + pre-crop fallback exactly as the mother agent would call it.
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
sys.path.insert(0, os.path.join(ROOT, "client"))

import locate  # noqa: E402
from batch_eval import MAT, PAIRS, shift_ncc  # noqa: E402
from hz_client import HzClient  # noqa: E402

OUT = os.path.join(ROOT, "out", "client_path")


def P(*parts):
    return os.path.join(MAT, *parts)


EXTRA = [
    ("831_2", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231738_831_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231738_831_2.png")),
    ("831_3", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231738_831_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231738_831_3.png")),
    ("831_4", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231738_831_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231738_831_4.png")),
    ("836", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231740_836_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231740_836_1.png")),
    ("837", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231741_837_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231741_837_1.png")),
    ("838", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231742_838_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231742_838_1.png")),
    ("839", P("梧林古村落华侨书屋", "质量二", "未处理", "微信图片_20261103231742_839_1.jpg"),
     P("梧林古村落华侨书屋", "质量二", "人工预裁", "微信图片_20261103231742_839_1.png")),
]

ANN_DIR = P("金井镇塘东村中西区95号", "质量二", "已人工预裁", "已经人工分线")
ANN_ORIG = P("金井镇塘东村中西区95号", "质量二", "未处理")


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    c = HzClient()
    rows = []

    def run(name, orig, ref, mode="A"):
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        quad = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        safe = "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in name)[:40]
        out_png = os.path.join(OUT, f"{safe}.png")
        r = c.clean_single(orig, quad, mode=mode, out_png=out_png)
        out_path = r.get("local_path") or ""
        s = None
        if out_path and os.path.exists(out_path):
            s = round(float(shift_ncc(Image.open(ref), Image.open(out_path))), 4)
        rows.append({"name": name, "quad_source": "manual_precrop", "locate": loc["score"],
                     "status": r.get("status"), "out": [r.get("width"), r.get("height")],
                     "residue": (r.get("review") or {}).get("border_residue_mean"),
                     "shift_ncc": s, "job": r.get("job")})
        print(f"{name:>8}  {r.get('width')}x{r.get('height')}  shift={s}  "
              f"resid={rows[-1]['residue']}  {r.get('status')}")

    for name, orig_rel, ref_rel, mode in PAIRS:
        run(name, P(orig_rel), P(ref_rel), mode)
    for name, orig, ref in EXTRA:
        run(name, orig, ref)

    # 4 red-frame annotations: locate each in the best matching original
    originals = [os.path.join(ANN_ORIG, f) for f in os.listdir(ANN_ORIG)
                 if f.lower().endswith((".jpg", ".png"))]
    for fn in sorted(os.listdir(ANN_DIR)):
        if not fn.lower().endswith((".jpg", ".png")):
            continue
        ref = os.path.join(ANN_DIR, fn)
        stem = os.path.splitext(fn)[0]
        same = [o for o in originals if os.path.splitext(os.path.basename(o))[0] == stem]
        if same:
            run(fn[-14:], same[0], ref, "auto")
            continue
        best = None
        for orig in originals:
            try:
                loc = locate.locate(orig, ref, work=700)
            except SystemExit:
                continue
            if best is None or loc["score"] > best[1]["score"]:
                best = (orig, loc)
        if best:
            run(fn[-14:], best[0], ref, "auto")

    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if (r.get("shift_ncc") or 0) >= 0.70)
    print(f"client-path content pass: {ok}/{len(rows)}")


if __name__ == "__main__":
    main()
