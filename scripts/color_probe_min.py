"""验证双通道融合策略：原始颜色距离与白平衡颜色距离的组合方式。

对比 raw / wb / min(raw,wb) / mean(raw,wb) / alpha0.7 在 9 种扰动下的表现。
只读参考库，结果写入 var/reports/color_min.json。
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
OUT_PATH = cp.OUT_DIR / "color_min.json"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def hist_hs(rgb: np.ndarray) -> np.ndarray:
    small = cp.resize_square(rgb)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [36, 16], [0, 180, 0, 256]).astype(np.float64)
    hist = hist.ravel()
    return hist / max(hist.sum(), 1e-9)


def sog6(rgb: np.ndarray) -> np.ndarray:
    f = rgb.astype(np.float64).reshape(-1, 3)
    means = np.power(np.mean(np.power(f, 6), axis=0), 1.0 / 6.0)
    scale = float(means.mean()) / np.maximum(means, 1e-6)
    return np.clip(rgb.astype(np.float64) * scale, 0, 255).astype(np.uint8)


def blend(rgb: np.ndarray, alpha: float) -> np.ndarray:
    balanced = sog6(rgb)
    out = (1.0 - alpha) * rgb.astype(np.float64) + alpha * balanced.astype(np.float64)
    return np.clip(out, 0, 255).astype(np.uint8)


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
    raw_feats = [hist_hs(v) for v in views]
    wb_feats = [hist_hs(sog6(v)) for v in views]
    a07_feats = [hist_hs(blend(v, 0.70)) for v in views]

    strategies = ("raw", "wb", "min", "mean", "alpha0.7")
    payload: dict = {"crop": CROP, "queries": len(measurable), "strategies": {}}

    for strategy in strategies:
        results: dict = {}
        for kind in rb.KINDS:
            ranks: list[int] = []
            focus: list[dict] = []
            for qi in measurable:
                qv = rb.perturb(views[qi], kind)
                q_raw = hist_hs(qv)
                q_wb = hist_hs(sog6(qv))
                q_a07 = hist_hs(blend(qv, 0.70))
                best: dict[str, float] = {}
                for j in range(len(records)):
                    if j == qi:
                        continue
                    d_raw = cp.hist_distance(q_raw, raw_feats[j])
                    d_wb = cp.hist_distance(q_wb, wb_feats[j])
                    d_a07 = cp.hist_distance(q_a07, a07_feats[j])
                    if strategy == "raw":
                        d = d_raw
                    elif strategy == "wb":
                        d = d_wb
                    elif strategy == "min":
                        d = min(d_raw, d_wb)
                    elif strategy == "mean":
                        d = 0.5 * (d_raw + d_wb)
                    else:
                        d = d_a07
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
                    focus.append({"image": names[qi], "rank": rank,
                                  "best_other": f"{alt[0]}:{round(alt[1], 6)}"})
            arr = np.array(ranks)
            results[kind] = {
                "top1": round(float(np.mean(arr == 1)), 4),
                "top3": round(float(np.mean(arr <= 3)), 4),
                "top5": round(float(np.mean(arr <= 5)), 4),
                "median_rank": float(np.median(arr)),
                "focus_108": focus,
            }
        payload["strategies"][strategy] = results
        b, w, c = results["none"], results["warm"], results["cool"]
        print(
            f"{strategy:8s} base={b['top1']:.3f} {[q['rank'] for q in b['focus_108']]} | "
            f"warm={w['top1']:.3f} {[q['rank'] for q in w['focus_108']]} | "
            f"cool={c['top1']:.3f} {[q['rank'] for q in c['focus_108']]} | "
            f"blur={results['blur']['top1']:.3f} jpeg={results['jpeg60']['top1']:.3f}"
        )

    cp.OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())