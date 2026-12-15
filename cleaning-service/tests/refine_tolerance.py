#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""How accurate must the VLM box be for the geometry snap to recover it?

Take the manual box as truth, perturb it (translate / rotate / scale), run
`/v1/rectify?refine=1`, and measure the IoU of the refined quad vs the truth.
"""
from __future__ import annotations

import json
import math
import os
import sys
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402
from batch_eval import MAT  # noqa: E402

BASE = "http://127.0.0.1:8765"
SAMPLES = [
    ("887", r"五店市喜园\质量二\未清洗\微信图片_20261104193814_887_1.jpg",
     r"五店市喜园\质量二\已人工预裁\微信图片_20261104193814_887_1.png"),
    ("861", r"五店市簪上头\质量二\未清洗\微信图片_20261104193516_861_1.jpg",
     r"五店市簪上头\质量二\已人工预裁\微信图片_20261104193516_861_1.png"),
    ("866", r"五店市簪上头\质量二\未清洗\微信图片_20261104193518_866_1.jpg",
     r"五店市簪上头\质量二\已人工预裁\微信图片_20261104193518_866_1.png"),
]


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


def translate(q, dx, dy):
    return [[x + dx, y + dy] for x, y in q]


def rotate(q, deg):
    cx = sum(p[0] for p in q) / 4
    cy = sum(p[1] for p in q) / 4
    r = math.radians(deg)
    return [[cx + (x - cx) * math.cos(r) - (y - cy) * math.sin(r),
             cy + (x - cx) * math.sin(r) + (y - cy) * math.cos(r)] for x, y in q]


def scale(q, k):
    cx = sum(p[0] for p in q) / 4
    cy = sum(p[1] for p in q) / 4
    return [[cx + (x - cx) * k, cy + (y - cy) * k] for x, y in q]


def main():
    rows = []
    for name, orig_rel, ref_rel in SAMPLES:
        orig = os.path.join(MAT, orig_rel)
        ref = os.path.join(MAT, ref_rel)
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        truth = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        tests = [("base", truth),
                 ("dx+15", translate(truth, 15, 0)), ("dx-15", translate(truth, -15, 0)),
                 ("dy+15", translate(truth, 0, 15)), ("dy-15", translate(truth, 0, -15)),
                 ("dx+30", translate(truth, 30, 0)), ("dy+30", translate(truth, 0, 30)),
                 ("rot+2", rotate(truth, 2)), ("rot-2", rotate(truth, -2)),
                 ("scale+4%", scale(truth, 1.04)), ("scale-4%", scale(truth, 0.96))]
        for label, q in tests:
            try:
                r = post_refine(orig, q)
                iou = round(float(S.quad_iou(truth, r["quad"])), 4)
                rows.append({"sample": name, "perturb": label, "iou": iou,
                             "refined": r["quad"], "job": r["job"]})
                print(f"{name}  {label:>9}  iou={iou:.3f}")
            except Exception as e:  # noqa: BLE001
                rows.append({"sample": name, "perturb": label, "error": str(e)})
                print(f"{name}  {label:>9}  ERROR {e}")
    out = os.path.join(ROOT, "out", "refine_tolerance.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r.get("iou", 0) >= 0.90)
    print(f"recovered (iou>=0.90): {ok}/{len(rows)}")


if __name__ == "__main__":
    main()
