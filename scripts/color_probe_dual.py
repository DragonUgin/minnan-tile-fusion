"""双通道颜色验证：原始颜色与 Shades-of-Gray 白平衡按 alpha 混合。

alpha=0 为纯原始颜色（判别力强、怕色温），alpha=1 为纯白平衡（色温稳、判别力弱），
扫描中间值寻找两者平衡点。只读参考库，结果写入 var/reports/color_dual.json。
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
ALPHAS = [0.0, 0.25, 0.40, 0.55, 0.70, 0.85, 1.0]
OUT_PATH = cp.OUT_DIR / "color_dual.json"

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
    if alpha <= 0.0:
        return rgb
    balanced = sog6(rgb)
    if alpha >= 1.0:
        return balanced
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
    payload: dict = {"crop": CROP, "queries": len(measurable), "alphas": {}}

    for alpha in ALPHAS:
        lib_feats = [hist_hs(blend(v, alpha)) for v in views]
        results: dict = {}
        for kind in rb.KINDS:
            ranks: list[int] = []
            focus: list[dict] = []
            for qi in measurable:
                qv = blend(rb.perturb(views[qi], kind), alpha)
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
        payload["alphas"][f"{alpha:.2f}"] = results
        base = results["none"]
        warm = results["warm"]
        cool = results["cool"]
        print(
            f"alpha={alpha:.2f} base top1={base['top1']:.3f} "
            f"108={[q['rank'] for q in base['focus_108']]} | "
            f"warm top1={warm['top1']:.3f} 108={[q['rank'] for q in warm['focus_108']]} | "
            f"cool top1={cool['top1']:.3f} 108={[q['rank'] for q in cool['focus_108']]}"
        )

    cp.OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())