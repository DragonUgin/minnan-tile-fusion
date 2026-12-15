#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Score one VLM answer against a manual pre-crop.

The VLM can be any model/chat: you only need to save its answer as JSON.
Accepted answer formats:
  {"quad": [[x1,y1],[x2,y2],[x3,y3],[x4,y4]]}
  {"points": [[x1,y1], ...]}          (same as quad)
  "x1,y1,x2,y2,x3,y3,x4,y4"           (raw string in a .txt)
  {"choice": 3} + --candidates cand.json   (1-based index into /v1/propose candidates)

Usage:
  python tests/score_vlm_answer.py --image orig.jpg --precrop crop.png --answer ans.json
  python tests/score_vlm_answer.py --image orig.jpg --precrop crop.png --answer ans.json --choice 3 --candidates cand.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402
from eval_locate_vlm import post_refine  # noqa: E402


def parse_quad(obj) -> list:
    if isinstance(obj, str):
        vals = [float(v) for v in obj.replace(";", ",").split(",") if v.strip()]
        if len(vals) != 8:
            raise ValueError("string answer needs 8 numbers")
        return [[vals[0], vals[1]], [vals[2], vals[3]], [vals[4], vals[5]], [vals[6], vals[7]]]
    if isinstance(obj, dict):
        q = obj.get("quad") or obj.get("points")
        if q is None and "choice" in obj:
            raise ValueError("choice answer needs --candidates")
        if q is None:
            raise ValueError("answer has no quad/points")
        if len(q) != 4:
            raise ValueError("quad needs 4 points")
        return [[float(p[0]), float(p[1])] for p in q]
    raise ValueError("unsupported answer")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--precrop", required=True, help="manual pre-crop = truth")
    ap.add_argument("--answer", required=True)
    ap.add_argument("--candidates", default="", help="candidates JSON from /v1/propose")
    ap.add_argument("--choice", type=int, default=0, help="1-based candidate index")
    a = ap.parse_args()

    with open(a.answer, encoding="utf-8-sig") as fh:
        obj = json.load(fh)

    loc = locate.locate(a.image, a.precrop, work=800)
    b = loc["box"]
    truth = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]

    if a.choice:
        with open(a.candidates, encoding="utf-8-sig") as fh:
            cands = json.load(fh)["candidates"]
        quad = cands[a.choice - 1]["quad"]
        source = f"choice {a.choice} ({cands[a.choice - 1]['name']})"
    else:
        quad = parse_quad(obj)
        source = "quad"

    raw = float(S.quad_iou(truth, quad))
    try:
        rr = post_refine(a.image, quad)
        snap = float(S.quad_iou(truth, rr["quad"]))
        refined = rr["quad"]
    except Exception as e:  # noqa: BLE001
        snap = raw
        refined = None
        print(f"[warn] refine failed: {e}", file=sys.stderr)

    out = {"source": source, "locate": loc["score"], "raw_iou": round(raw, 4),
           "snap_iou": round(snap, 4), "pass": snap >= 0.90, "micro": 0.75 <= snap < 0.90,
           "truth_quad": truth, "answer_quad": quad, "refined_quad": refined}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
