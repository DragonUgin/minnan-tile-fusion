#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Stage-1 acceptance: let a VLM locate each brick blind, compare to the manual box.

Run with the mother agent's vision endpoint configured:
  set HZ_VLM_BASE=... HZ_VLM_API_KEY=... HZ_VLM_MODEL=...
  python tests/eval_locate_vlm.py

No endpoint -> exits 2 and says so; it does not fake an automatic result.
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
sys.path.insert(0, os.path.join(ROOT, "client"))

import locate  # noqa: E402
import seams as S  # noqa: E402
import vlm_locate  # noqa: E402
from batch_eval import PAIRS, MAT  # noqa: E402

OUT = os.path.join(ROOT, "out", "locate_vlm")
BASE = "http://127.0.0.1:8765"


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
    if not (os.environ.get("HZ_VLM_BASE") and os.environ.get("HZ_VLM_API_KEY")
            and os.environ.get("HZ_VLM_MODEL")):
        print("HZ_VLM_BASE / HZ_VLM_API_KEY / HZ_VLM_MODEL not set: stage-1 protocol ready, "
              "not run. Configure the mother agent's vision endpoint and rerun.")
        sys.exit(2)
    os.makedirs(OUT, exist_ok=True)
    rows = []
    for name, orig_rel, ref_rel, mode in PAIRS:
        orig = os.path.join(MAT, orig_rel)
        ref = os.path.join(MAT, ref_rel)
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        manual = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        try:
            v = vlm_locate.locate(orig)
        except Exception as e:  # noqa: BLE001
            rows.append({"name": name, "error": str(e), "status": "error"})
            print(f"{name:>18}  ERROR {e}")
            continue
        raw_iou = round(float(S.quad_iou(manual, v["quad"])), 4)
        try:
            rr = post_refine(orig, v["quad"])
            snap_iou = round(float(S.quad_iou(manual, rr["quad"])), 4)
            refined = rr["quad"]
        except Exception as e:  # noqa: BLE001
            snap_iou, refined = raw_iou, v["quad"]
            rr = {"error": str(e)}
        iou = snap_iou
        status = "one_shot" if iou >= 0.90 else ("micro" if iou >= 0.75 else "fail")
        rows.append({"name": name, "mode": mode, "raw_iou": raw_iou, "snap_iou": snap_iou,
                     "status": status, "manual_quad": manual, "vlm_quad": v["quad"],
                     "refined_quad": refined, "refine_job": rr.get("job"),
                     "vlm_complete": v.get("complete"), "vlm_confidence": v.get("confidence"),
                     "note": v.get("note", "")})
        print(f"{name:>18}  raw={raw_iou:.3f}  snap={snap_iou:.3f}  {status}  "
              f"conf={v.get('confidence')}")
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("status") == "one_shot")
    micro = sum(1 for r in rows if r.get("status") == "micro")
    fail = sum(1 for r in rows if r.get("status") in ("fail", "error"))
    print(f"one-shot {ok}/{len(rows)}  micro {micro}  fail {fail}")


if __name__ == "__main__":
    main()
