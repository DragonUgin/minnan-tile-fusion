#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Score a C-end VLM's structured report (3 images) against manual pre-crops.

Report schema (what the prompt asks the VLM to output):
{
 "model": "...",
 "images": [
   {"id":"image_1","quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],
    "coord_space":"normalized_0_1","complete":true,"confidence":0.8,
    "note":"...","edge_check":{"top":"brick_face",...}}
 ]
}

Default mapping: image_1=887, image_2=888, image_3=866.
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
from batch_eval import MAT, PAIRS  # noqa: E402
from eval_locate_vlm import post_refine  # noqa: E402

BY_KEY = {name.split()[0]: (name, orig, ref, mode) for name, orig, ref, mode in PAIRS}
DEFAULT = [("image_1", "887"), ("image_2", "888"), ("image_3", "866")]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", required=True)
    ap.add_argument("--map", default="", help="optional JSON {image_id: key}")
    a = ap.parse_args()
    mapping = dict(DEFAULT)
    if a.map:
        with open(a.map, encoding="utf-8-sig") as fh:
            mapping.update(json.load(fh))

    with open(a.report, encoding="utf-8-sig") as fh:
        report = json.load(fh)
    rows = []
    for ent in report.get("images", []):
        iid = ent.get("id", "")
        key = mapping.get(iid)
        if not key or key not in BY_KEY:
            rows.append({"id": iid, "error": "no mapping"})
            continue
        name, orig_rel, ref_rel, mode = BY_KEY[key]
        orig = os.path.join(MAT, orig_rel)
        ref = os.path.join(MAT, ref_rel)
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        truth = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        q = [[float(p[0]), float(p[1])] for p in ent.get("quad", [])]
        if len(q) != 4:
            rows.append({"id": iid, "key": key, "error": "quad must have 4 points"})
            print(f"{iid} ({key})  ERROR quad")
            continue
        if ent.get("coord_space", "normalized_0_1").startswith("normalized"):
            im = Image.open(orig)
            w, h = im.size
            q = [[p[0] * w, p[1] * h] for p in q]
        raw = float(S.quad_iou(truth, q))
        try:
            rr = post_refine(orig, q)
            snap = float(S.quad_iou(truth, rr["quad"]))
            snapped = rr["quad"]
        except Exception as e:  # noqa: BLE001
            snap, snapped = raw, None
            print(f"[warn] {iid} refine failed: {e}", file=sys.stderr)
        status = "one_shot" if snap >= 0.90 else ("micro" if snap >= 0.75 else "fail")
        import math
        def asp(q):
            w = (math.dist(q[0], q[1]) + math.dist(q[3], q[2])) / 2
            h = (math.dist(q[1], q[2]) + math.dist(q[0], q[3])) / 2
            return w / max(h, 1e-6)
        pred_asp, truth_asp = asp(q), asp(truth)
        shape_ok = abs(math.log(pred_asp / truth_asp)) < math.log(1.30)
        rows.append({"id": iid, "key": key, "raw_iou": round(raw, 4),
                     "snap_iou": round(snap, 4), "status": status,
                     "pred_aspect": round(pred_asp, 3), "truth_aspect": round(truth_asp, 3),
                     "shape_ok": bool(shape_ok),
                     "complete": ent.get("complete"), "confidence": ent.get("confidence"),
                     "note": ent.get("note", ""), "truth": truth,
                     "answer": q, "snapped": snapped})
        print(f"{iid:>8} ({key})  raw={raw:.3f}  snap={snap:.3f}  {status}  "
              f"aspect={pred_asp:.2f}/{truth_asp:.2f} shape_ok={shape_ok}  "
              f"complete={ent.get('complete')} conf={ent.get('confidence')}")

    out = os.path.join(ROOT, "out", "vlm_report_score.json")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("status") == "one_shot")
    print(f"one-shot {ok}/{len(rows)}  (report: {out})")


if __name__ == "__main__":
    main()
