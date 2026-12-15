#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2 held-out evaluation: YOLO tile detector on WHOLE photos never seen in training.

Run with the project venv (ultralytics + torch):
  .venv\\Scripts\\python tests\\eval_detector_heldout.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import uuid

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402
from batch_eval import MAT  # noqa: E402

WEIGHTS = os.path.join(ROOT, "third_party", "tile_detector", "runs", "tile_yolov8n", "weights", "best.pt")
BASE = "http://127.0.0.1:8765"

HELD = [
    ("838", os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231742_838_1.jpg"),
     os.path.join(MAT, r"梧林古村落华侨书屋\质量二\人工预裁\微信图片_20261103231742_838_1.png")),
    ("839", os.path.join(MAT, r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231742_839_1.jpg"),
     os.path.join(MAT, r"梧林古村落华侨书屋\质量二\人工预裁\微信图片_20261103231742_839_1.png")),
]
ANN = os.path.join(MAT, r"金井镇塘东村中西区95号\质量二\已人工预裁\已经人工分线")
ORIG = os.path.join(MAT, r"金井镇塘东村中西区95号\质量二\未处理")


def post_refine(image: str, quad) -> dict:
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def field(k, v):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())

    field("quad", ",".join(str(v) for p in quad for v in p))
    field("mode", "auto")
    field("refine", "1")
    field("refine_radius", "30")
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
    from ultralytics import YOLO

    if not os.path.exists(WEIGHTS):
        raise SystemExit(f"weights not found: {WEIGHTS}")
    model = YOLO(WEIGHTS)
    pairs = list(HELD)
    originals = [os.path.join(ORIG, f) for f in os.listdir(ORIG) if f.lower().endswith((".jpg", ".png"))]
    for fn in sorted(os.listdir(ANN)):
        if not fn.lower().endswith((".jpg", ".png")):
            continue
        stem = os.path.splitext(fn)[0]
        same = [o for o in originals if os.path.splitext(os.path.basename(o))[0] == stem]
        if same:
            pairs.append((stem[-6:], same[0], os.path.join(ANN, fn)))
            continue
        best = None
        for o in originals:
            try:
                loc = locate.locate(o, os.path.join(ANN, fn), work=700)
            except SystemExit:
                continue
            if best is None or loc["score"] > best[1]["score"]:
                best = (o, loc)
        if best:
            pairs.append((stem[-6:], best[0], os.path.join(ANN, fn)))

    rows = []
    for name, orig, ref in pairs:
        loc = locate.locate(orig, ref, work=800)
        b = loc["box"]
        manual = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
        res = model.predict(orig, imgsz=640, conf=0.10, verbose=False)[0]
        boxes = res.boxes.xyxy.cpu().numpy() if res.boxes is not None else np.zeros((0, 4))
        best = None
        for box in boxes[:8]:
            x0, y0, x1, y1 = [float(v) for v in box]
            quad = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
            raw = float(S.quad_iou(manual, quad))
            try:
                rr = post_refine(orig, quad)
                snap = float(S.quad_iou(manual, rr["quad"]))
            except Exception:  # noqa: BLE001
                snap = raw
            rec = {"raw_iou": round(raw, 4), "snap_iou": round(snap, 4), "box": [round(v) for v in box]}
            if best is None or rec["snap_iou"] > best["snap_iou"]:
                best = rec
        status = "one_shot" if best and best["snap_iou"] >= 0.90 else (
            "micro" if best and best["snap_iou"] >= 0.75 else "fail")
        rows.append({"name": name, "n_boxes": int(len(boxes)), "best": best, "status": status})
        print(f"{name:>6}  boxes={len(boxes)}  best_raw={best['raw_iou'] if best else None}  "
              f"best_snap={best['snap_iou'] if best else None}  {status}")
    out = os.path.join(ROOT, "out", "b2_heldout")
    os.makedirs(out, exist_ok=True)
    with open(os.path.join(out, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    ok = sum(1 for r in rows if r["status"] == "one_shot")
    micro = sum(1 for r in rows if r["status"] == "micro")
    print(f"held-out: one-shot {ok}/{len(rows)}  micro {micro}  fail {len(rows)-ok-micro}")


if __name__ == "__main__":
    main()
