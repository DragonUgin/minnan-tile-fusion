# -*- coding: utf-8 -*-
"""Feasibility test: perturb a known quad, snap it back, measure IoU."""
import json
import sys
import time

import numpy as np

sys.path.insert(0, r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\src")
import seams as S
import hz

IMG = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材\五店市喜园\质量二\未清洗\微信图片_20261104193814_887_1.jpg"
GT = np.array([[734, 799], [2700, 799], [2700, 2628], [734, 2628]], dtype=float)


def main():
    gray = S.load_gray(IMG)
    rng = np.random.default_rng(0)
    ious, errs = [], []
    t0 = time.time()
    for i in range(8):
        q = GT + rng.normal(0, 25, GT.shape)
        out = S.snap_quad(gray, q, radius=55, stations=80)
        sq = np.array(out["quad"])
        iou = S.quad_iou(sq, GT)
        err = np.linalg.norm(sq - GT, axis=1)
        ious.append(iou)
        errs.append(err)
        print(f"trial {i}: iou={iou:.4f} corners={np.round(err,1).tolist()}")
    print("mean iou", round(float(np.mean(ious)), 4), "mean corner err", round(float(np.mean(errs)), 2),
          "sec/case", round((time.time() - t0) / 8, 2))

    q = GT + rng.normal(0, 25, GT.shape)
    out = S.snap_quad(gray, q, radius=55, stations=80)
    spec = {
        "quads": [
            {"pts": GT.tolist(), "label": "GT", "color": [0, 255, 0]},
            {"pts": q.tolist(), "label": "coarse", "color": [255, 0, 0]},
            {"pts": out["quad"], "label": "snapped", "color": [0, 160, 255]},
        ]
    }
    img = hz.load_rgb(IMG)
    im = hz.draw_spec(img, spec)
    hz.preview(im, r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体\out\snap_test.png", 1400)
    print(json.dumps({"edges": [{"hist": e["history"]} for e in out["edges"]]}, indent=1)[:2000])


if __name__ == "__main__":
    main()
