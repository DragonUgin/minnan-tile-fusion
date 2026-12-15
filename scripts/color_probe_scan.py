"""颜色特征扫描：裁剪比例 × 直方图变体 × 融合权重。

只读参考库，复用 color_probe 的评估函数，结果写入 var/reports/color_scan.json。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import color_probe as cp

OUT_PATH = cp.OUT_DIR / "color_scan.json"
CROPS = [0.40, 0.50, 0.60, 0.70, 1.00]
WEIGHTS = [0.0, 0.15, 0.30, 0.45]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def hist_h(rgb: np.ndarray) -> np.ndarray:
    small = cp.resize_square(rgb)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0], None, [36], [0, 180]).astype(np.float64).ravel()
    return hist / max(hist.sum(), 1e-9)


def hist_satw(rgb: np.ndarray) -> np.ndarray:
    small = cp.resize_square(rgb)
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    h = (hsv[:, :, 0].astype(np.int64) * 36) // 180
    s = hsv[:, :, 1].astype(np.float64) / 255.0
    w = (s * s).ravel()
    hist = np.bincount(h.ravel(), weights=w, minlength=36).astype(np.float64)
    return hist / max(hist.sum(), 1e-9)


def dist_matrix_hist(vectors: list[np.ndarray]) -> np.ndarray:
    n = len(vectors)
    out = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        for j in range(i + 1, n):
            d = cp.hist_distance(vectors[i], vectors[j])
            out[i, j] = out[j, i] = d
    return out


def summarize(m: dict) -> dict:
    keys = (
        "measurable_queries",
        "top1",
        "top3",
        "top5",
        "pair_auc",
        "same_dist_median",
        "other_dist_median",
        "margin_median",
        "margin_positive_rate",
    )
    return {k: round(m[k], 4) for k in keys}


def focus_summary(dist: np.ndarray, labels: list[str], names: list[str]) -> list[dict]:
    f = cp.focus_report(dist, labels, names, cp.FOCUS_LABEL)
    return [
        {
            "image": q["image"],
            "rank": q["rank_of_target"],
            "same_dist": q["same_dist"],
            "best_other": f"{q['best_other_label']}:{q['best_other_dist']}",
            "margin": q["margin"],
        }
        for q in f["queries"]
    ]


def main() -> int:
    rows = cp.read_index()
    records = [
        {"path": cp.LIB_ROOT / r["新文件"].strip(), "name": r["新文件"].strip(), "label": r["款"].strip()}
        for r in rows
    ]
    labels = [r["label"] for r in records]
    names = [r["name"] for r in records]

    payload: dict = {"crops": CROPS, "weights": WEIGHTS, "results": {}}

    for crop in CROPS:
        feats = []
        h_hs, h_h, h_satw = [], [], []
        for rec in records:
            rgb = cp.imread_rgb(rec["path"])
            if rgb is None:
                raise SystemExit(f"decode failed: {rec['name']}")
            view = rgb if crop >= 1.0 else cp.center_crop(rgb, crop)
            f = cp.color_features(view)
            feats.append(f)
            h_hs.append(f["hist"])
            h_h.append(hist_h(view))
            h_satw.append(hist_satw(view))

        emd, _ = cp.build_matrices(feats)
        emd_n, emd_lo, emd_hi = cp.normalize(emd)
        d_hs = dist_matrix_hist(h_hs)
        d_h = dist_matrix_hist(h_h)
        d_satw = dist_matrix_hist(h_satw)

        entry: dict = {"emd_scale": [round(emd_lo, 3), round(emd_hi, 3)], "features": {}, "fusion": {}}
        for fname, dmat in (("hist_hs", d_hs), ("hist_h", d_h), ("hist_satw", d_satw)):
            metrics = cp.evaluate(dmat, labels)
            entry["features"][fname] = summarize(metrics)
            entry["features"][fname]["focus_108"] = focus_summary(dmat, labels, names)

        for fname, dmat in (("hist_hs", d_hs), ("hist_h", d_h), ("hist_satw", d_satw)):
            dn, _, _ = cp.normalize(dmat)
            for w in WEIGHTS:
                fused = w * emd_n + (1 - w) * dn
                m = cp.evaluate(fused, labels)
                key = f"{fname}_emd{w:.2f}"
                entry["fusion"][key] = summarize(m)
                entry["fusion"][key]["focus_108"] = focus_summary(fused, labels, names)

        payload["results"][f"crop_{int(crop * 100):03d}"] = entry

        print(f"\n=== crop {crop:.2f} ===")
        for fname in ("hist_hs", "hist_h", "hist_satw"):
            m = entry["features"][fname]
            print(
                f"  {fname:10s} top1={m['top1']:.3f} top3={m['top3']:.3f} "
                f"top5={m['top5']:.3f} auc={m['pair_auc']:.3f}"
            )
            for q in m["focus_108"]:
                print(f"     108 {q['image'][-16:]:16s} rank={q['rank']} other={q['best_other']}")
        best = max(entry["fusion"].items(), key=lambda kv: (kv[1]["top1"], kv[1]["top3"]))
        print(f"  best fusion: {best[0]} top1={best[1]['top1']:.3f} top3={best[1]['top3']:.3f}")

    cp.OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n扫描结果写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())