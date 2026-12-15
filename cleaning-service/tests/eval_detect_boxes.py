#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B-path evaluation: Grounding DINO proposals + geometry snap vs manual boxes.

Run with the detector venv:
  .venv\\Scripts\\python.exe tests\\eval_detect_boxes.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "client"))

import locate  # noqa: E402
import seams as S  # noqa: E402
import detect_boxes  # noqa: E402
from batch_eval import PAIRS, MAT  # noqa: E402

BASE = "http://127.0.0.1:8765"
OUT = os.path.join(ROOT, "out", "detect_boxes")


def post_refine(image: str, quad, radius: float = 30) -> dict:
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def field(k, v):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())

    field("quad", ",".join(str(v) for p in quad for v in p))
    field("mode", "A")
    field("refine", "1")
    field("refine_radius", str(radius))
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    with open(image, "rb") as fh:
        body.extend(fh.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/rectify", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for name, orig_rel, ref_rel, mode in PAIRS:
        orig = os.path.join(MAT, orig_rel)
        ref = os.path.join(MAT, ref_rel)
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        manual = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        try:
            det = detect_boxes.detect(orig, threshold=0.15)
        except Exception as e:  # noqa: BLE001
            rows.append({"name": name, "error": str(e)})
            print(f"{name:>18}  ERROR {e}")
            continue
        cands = det["boxes"][:6]
        best = None
        for c in cands:
            raw = float(S.quad_iou(manual, c["quad"]))
            try:
                rr = post_refine(orig, c["quad"])
                snap = float(S.quad_iou(manual, rr["quad"]))
            except Exception:  # noqa: BLE001
                snap = raw
            rec = {"label": c["label"], "score": c["score"], "raw_iou": round(raw, 4),
                   "snap_iou": round(snap, 4), "quad": c["quad"]}
            if best is None or rec["snap_iou"] > best["snap_iou"]:
                best = rec
        status = "one_shot" if best and best["snap_iou"] >= 0.90 else (
            "micro" if best and best["snap_iou"] >= 0.75 else "fail")
        rows.append({"name": name, "mode": mode, "n_boxes": len(cands),
                     "best": best, "status": status, "manual_quad": manual})
        print(f"{name:>18}  boxes={len(cands)}  best_raw={best['raw_iou'] if best else None}  "
              f"best_snap={best['snap_iou'] if best else None}  {status}")
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("status") == "one_shot")
    micro = sum(1 for r in rows if r.get("status") == "micro")
    fail = sum(1 for r in rows if r.get("status") in ("fail", "error"))
    print(f"one-shot {ok}/{len(rows)}  micro {micro}  fail {fail}")


if __name__ == "__main__":
    main()
