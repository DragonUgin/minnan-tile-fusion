#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Evaluate against the 'seam-annotated' manual crops (red border = seam rectangle).

The red border sits on the seam, so the annotated crop itself is the manual seam
ground truth.  We locate it in the original and compare our output quad to it.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402
from batch_eval import image_path_from_url, shift_ncc  # noqa: E402

BASE = "http://127.0.0.1:8765"
ROOT = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材\金井镇塘东村中西区95号\质量二"
ANN = os.path.join(ROOT, "已人工预裁", "已经人工分线")
ORIG = os.path.join(ROOT, "未处理")
OUT = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\out\annotated_eval"


def post_clean(image: str, quad) -> dict:
    import uuid
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def field(name, value):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    field("quad", ",".join(str(v) for p in quad for v in p))
    field("mode", "auto")
    field("size", "1024")
    field("tier", "full")
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    with open(image, "rb") as fh:
        body.extend(fh.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/clean", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main():
    os.makedirs(OUT, exist_ok=True)
    originals = [os.path.join(ORIG, f) for f in os.listdir(ORIG) if f.lower().endswith((".jpg", ".png"))]
    rows = []
    for fn in sorted(os.listdir(ANN)):
        if not fn.lower().endswith((".jpg", ".png")):
            continue
        ann_path = os.path.join(ANN, fn)
        best = None
        for orig in originals:
            try:
                loc = locate.locate(orig, ann_path)
            except SystemExit:
                continue
            if best is None or loc["score"] > best[1]["score"]:
                best = (orig, loc)
        if best is None:
            print(fn, "locate failed")
            continue
        orig, loc = best
        box = loc["box"]
        quad = [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]]
        r = post_clean(orig, quad)
        iou = round(S.quad_iou(quad, r["quad"]), 4)
        residue = r["review"]["border_residue_mean"]
        try:
            s_ncc = round(shift_ncc(Image.open(ann_path), Image.open(image_path_from_url(r["image_url"]))), 4)
        except Exception:  # noqa: BLE001
            s_ncc = None
        rows.append({"annotated": fn, "original": os.path.basename(orig),
                     "locate_score": loc["score"], "box": box,
                     "out": [r["width"], r["height"]], "upscaled": r["upscaled"],
                     "quad_iou": iou, "residue": residue, "shift_ncc": s_ncc,
                     "framing_complete": r.get("framing_complete"),
                     "job": r["job"]})
        print(f"{fn[-18:]:>18}  locate={loc['score']:.3f}  out={r['width']}x{r['height']}  "
              f"iou={iou}  resid={residue:.4f}  shift_ncc={s_ncc}")
    with open(os.path.join(OUT, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    if rows:
        print(f"mean quad_iou {sum(x['quad_iou'] for x in rows)/len(rows):.4f}  "
              f"mean residue {sum(x['residue'] for x in rows)/len(rows):.4f}")


if __name__ == "__main__":
    main()
