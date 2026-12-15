"""验证颜色恒常性对色温扰动的修复效果。

对比三种前置处理：无白平衡、灰度世界、Shades-of-Gray(p=6)，
在 9 种采集扰动下测量 HSV H×S 直方图的 Top-K 同款召回。
只读参考库，结果写入 var/reports/color_wb.json。
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import color_probe as cp
import color_probe_robust as rb

CROP = 0.50
OUT_PATH = cp.OUT_DIR / "color_wb.json"
METHODS = ["none", "gray", "sog6"]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def hist_hs(rgb: np.ndarray) -> np.ndarray:
    small = cp.resize_square(rgb)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [36, 16], [0, 180, 0, 256]).astype(np.float64)
    hist = hist.ravel()
    return hist / max(hist.sum(), 1e-9)


def white_balance(rgb: np.ndarray, method: str) -> np.ndarray:
    if method == "none":
        return rgb
    f = rgb.astype(np.float64).reshape(-1, 3)
    if method == "gray":
        means = f.mean(axis=0)
    elif method == "sog6":
        means = np.power(np.mean(np.power(f, 6), axis=0), 1.0 / 6.0)
    else:
        raise ValueError(method)
    target = float(means.mean())
    scale = target / np.maximum(means, 1e-6)
    out = np.clip(rgb.astype(np.float64) * scale, 0, 255).astype(np.uint8)
    return out


def main() -> int:
    rows = cp.read_index()
    records = [
        {"path": cp.LIB_ROOT / r["新文件"].strip(), "name": r["新文件"].strip(), "label": r["款"].strip()}
        for r in rows
    ]
    labels = [r["label"] for r in records]
    names = [r["name"] for r in records]
    counts = Counter(labels)

    views: list[np.ndarray] = []
    for rec in records:
        rgb = cp.imread_rgb(rec["path"])
        if rgb is None:
            raise SystemExit(f"decode failed: {rec['name']}")
        views.append(cp.center_crop(rgb, CROP))

    measurable = [i for i in range(len(records)) if counts[labels[i]] >= 2]
    payload: dict = {"crop": CROP, "queries": len(measurable), "methods": {}}

    for method in METHODS:
        lib_feats = [hist_hs(white_balance(v, method)) for v in views]
        payload["methods"][method] = {}
        print(f"\n=== 白平衡 {method} ===")
        for kind in rb.KINDS:
            ranks: list[int] = []
            focus: list[dict] = []
            for qi in measurable:
                qv = rb.perturb(views[qi], kind)
                qv = white_balance(qv, method)
                qf = hist_hs(qv)
                best: dict[str, float] = {}
                for j, lf in enumerate(lib_feats):
                    if j == qi:
                        continue
                    d = cp.hist_distance(qf, lf)
                    lb = labels[j]
                    if lb not in best or d < best[lb]:
                        best[lb] = d
                ranked = sorted(best.items(), key=lambda kv: kv[1])
                order = [lb for lb, _ in ranked]
                true = labels[qi]
                rank = order.index(true) + 1
                ranks.append(rank)
                if true == cp.FOCUS_LABEL:
                    alt = ranked[1] if ranked[0][0] == true else ranked[0]
                    focus.append(
                        {
                            "image": names[qi],
                            "rank": rank,
                            "best_other": f"{alt[0]}:{round(alt[1], 6)}",
                        }
                    )
            arr = np.array(ranks)
            row = {
                "top1": round(float(np.mean(arr == 1)), 4),
                "top3": round(float(np.mean(arr <= 3)), 4),
                "top5": round(float(np.mean(arr <= 5)), 4),
                "median_rank": float(np.median(arr)),
                "focus_108": focus,
            }
            payload["methods"][method][kind] = row
            print(
                f"{kind:14s} top1={row['top1']:.3f} top3={row['top3']:.3f} "
                f"top5={row['top5']:.3f} median={row['median_rank']:.0f} "
                f"108=[{','.join(str(q['rank']) for q in focus)}]"
            )

    cp.OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())