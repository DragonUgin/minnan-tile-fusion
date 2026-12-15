"""颜色特征鲁棒性测试：对查询图施加光照/色温/压缩/模糊扰动。

库特征保持原图，查询图扰动后重新提取，检验颜色比对在真实采集条件下是否稳定。
只读参考库，结果写入 var/reports/color_robust.json。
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

CROP = 0.50
OUT_PATH = cp.OUT_DIR / "color_robust.json"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def features(rgb: np.ndarray) -> np.ndarray:
    return cp.color_features(rgb)["hist"]


def perturb(rgb: np.ndarray, kind: str) -> np.ndarray:
    if kind == "none":
        return rgb
    f = rgb.astype(np.float32)
    if kind == "bright_up":
        return np.clip(f * 1.20, 0, 255).astype(np.uint8)
    if kind == "bright_down":
        return np.clip(f * 0.80, 0, 255).astype(np.uint8)
    if kind == "contrast_up":
        return np.clip((f - 128.0) * 1.30 + 128.0, 0, 255).astype(np.uint8)
    if kind == "warm":
        out = f.copy()
        out[..., 0] *= 1.12
        out[..., 2] *= 0.88
        return np.clip(out, 0, 255).astype(np.uint8)
    if kind == "cool":
        out = f.copy()
        out[..., 0] *= 0.88
        out[..., 2] *= 1.12
        return np.clip(out, 0, 255).astype(np.uint8)
    if kind == "blur":
        return cv2.GaussianBlur(rgb, (0, 0), 1.5)
    if kind == "jpeg60":
        ok, enc = cv2.imencode(
            ".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 60]
        )
        if not ok:
            raise RuntimeError("jpeg encode failed")
        return cv2.cvtColor(cv2.imdecode(enc, cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
    if kind == "lowres":
        h, w = rgb.shape[:2]
        small = cv2.resize(rgb, (max(8, w // 3), max(8, h // 3)), interpolation=cv2.INTER_AREA)
        return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
    raise ValueError(kind)


KINDS = [
    "none",
    "bright_up",
    "bright_down",
    "contrast_up",
    "warm",
    "cool",
    "blur",
    "jpeg60",
    "lowres",
]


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
    lib_feats: list[np.ndarray] = []
    for rec in records:
        rgb = cp.imread_rgb(rec["path"])
        if rgb is None:
            raise SystemExit(f"decode failed: {rec['name']}")
        view = cp.center_crop(rgb, CROP)
        views.append(view)
        lib_feats.append(features(view))

    measurable = [i for i in range(len(records)) if counts[labels[i]] >= 2]
    payload: dict = {"crop": CROP, "queries": len(measurable), "kinds": {}}

    for kind in KINDS:
        ranks: list[int] = []
        focus_ranks: list[dict] = []
        for qi in measurable:
            qfeat = features(perturb(views[qi], kind))
            best: dict[str, float] = {}
            for j, lf in enumerate(lib_feats):
                if j == qi:
                    continue
                d = cp.hist_distance(qfeat, lf)
                lb = labels[j]
                if lb not in best or d < best[lb]:
                    best[lb] = d
            ranked = sorted(best.items(), key=lambda kv: kv[1])
            order = [lb for lb, _ in ranked]
            true = labels[qi]
            rank = order.index(true) + 1
            ranks.append(rank)
            if true == cp.FOCUS_LABEL:
                focus_ranks.append(
                    {
                        "image": names[qi],
                        "rank": rank,
                        "same_dist": round(best[true], 6),
                        "best_other": f"{ranked[1][0] if ranked[0][0] == true else ranked[0][0]}"
                        f":{round(ranked[1][1] if ranked[0][0] == true else ranked[0][1], 6)}",
                    }
                )
        arr = np.array(ranks)
        payload["kinds"][kind] = {
            "top1": round(float(np.mean(arr == 1)), 4),
            "top3": round(float(np.mean(arr <= 3)), 4),
            "top5": round(float(np.mean(arr <= 5)), 4),
            "median_rank": float(np.median(arr)),
            "focus_108": focus_ranks,
        }
        k = payload["kinds"][kind]
        print(
            f"{kind:14s} top1={k['top1']:.3f} top3={k['top3']:.3f} "
            f"top5={k['top5']:.3f} median_rank={k['median_rank']:.0f}"
        )
        for q in focus_ranks:
            print(f"    108 {q['image'][-16:]:16s} rank={q['rank']} other={q['best_other']}")

    cp.OUT_DIR.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n鲁棒性结果写入 {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())