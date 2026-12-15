#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Best-of-3 VLM locate on all 19 unique manual truths.

dev      = the 9 pairs used while tuning prompts (batch_eval.PAIRS)
holdout  = 7 extra pre-crops + 3 red-frame annotations never used for prompt tuning
(191050 appears in both dev and the red-frame set; counted once, in dev.)
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "client"))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402
import vlm_locate  # noqa: E402
from batch_eval import MAT, PAIRS as DEV_PAIRS  # noqa: E402
from eval_more_precrops import PAIRS as EXTRA_PAIRS  # noqa: E402

BASE = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材\金井镇塘东村中西区95号\质量二"
ORIG = os.path.join(BASE, "未处理")
ANN = os.path.join(BASE, "已人工预裁", "已经人工分线")


def P(*parts):
    return os.path.join(MAT, *parts)


def main() -> None:
    dev = [(n.split()[0], os.path.join(MAT, o), os.path.join(MAT, r)) for n, o, r, m in DEV_PAIRS]
    dev_names = {n for n, _, _ in dev}
    extra = [(n, o, r) for n, o, r in EXTRA_PAIRS if n not in dev_names]
    red = []
    for key, ofn, afn in (
        ("191107", "微信图片_2026-11-05_191107_076.jpg", "微信图片_2026-11-05_191107_076.png"),
        ("191137", "微信图片_2026-11-05_191137_550.jpg", "微信图片_2026-11-05_191137_550.png"),
        ("191247", "微信图片_2026-11-05_191250_859.jpg", "微信图片_2026-11-05_191247_303.png"),
    ):
        if key not in dev_names:
            red.append((key, os.path.join(ORIG, ofn), os.path.join(ANN, afn)))

    rows = []
    for group, items in (("dev", dev), ("holdout", extra + red)):
        for name, orig, ref in items:
            try:
                loc = vlm_locate.locate(orig, samples=3)
                box = locate.locate(orig, ref, work=800)["box"]
                truth = [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]]
                quad = loc.get("snapped_quad") or loc["quad"]
                iou = float(S.quad_iou(truth, quad))
                status = "one_shot" if iou >= 0.90 else ("micro" if iou >= 0.75 else "fail")
                rows.append({"group": group, "name": name, "snap_iou": round(iou, 4),
                             "status": status, "select_key": loc.get("select_key"),
                             "select_score": loc.get("select_score"),
                             "n_candidates": len(loc.get("candidates", [])),
                             "quad": quad, "truth": truth,
                             "vlm_note": loc.get("note", "")})
                print(f"{group:>7} {name:>8}  iou={iou:.3f}  {status}  key={loc.get('select_key')}")
            except Exception as e:  # noqa: BLE001
                rows.append({"group": group, "name": name, "error": str(e)[:200]})
                print(f"{group:>7} {name:>8}  ERROR {str(e)[:120]}")

    out = os.path.join(ROOT, "out", "locate_all")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    for group in ("dev", "holdout"):
        g = [r for r in rows if r.get("group") == group and "snap_iou" in r]
        one = sum(1 for r in g if r["status"] == "one_shot")
        mic = sum(1 for r in g if r["status"] == "micro")
        print(f"{group}: one_shot {one}/{len(g)}  micro {mic}  fail {len(g)-one-mic}")


if __name__ == "__main__":
    main()
