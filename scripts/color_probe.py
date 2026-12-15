"""离线验证：仅用颜色特征能否区分真实花砖款（不接入产品链路）。

只读参考库，产物写入 var/reports/。用于回答：
1. 同款不同图能否被颜色特征排到最前（Top-1/3/5 同款率）；
2. 款108 两张图与其他 140 款的距离分布与 margin；
3. 颜色分量（主色 EMD / HS 直方图 / 融合）各自的区分度。

评估口径：
- 只有同款 >= 2 张图的款可做“留一图同款召回”，其余单图款只作为干扰项；
- 所有距离均排除“同一文件自比”，避免虚高。
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from sklearn.cluster import KMeans
from sklearn.metrics import roc_auc_score

LIB_ROOT = Path(
    r"C:\Users\欣宇\Desktop\华为ICT 张哲贤队\花砖库_编号版_20261119\花砖库_编号版_20261119"
)
OUT_DIR = Path(__file__).resolve().parents[1] / "var" / "reports"
WORK_SIDE = 224
K_COLORS = 5
SAMPLE_PIXELS = 6000
PIXEL_SEED = 20261120
FOCUS_LABEL = "108"

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def read_index() -> list[dict[str, str]]:
    with (LIB_ROOT / "_索引.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def imread_rgb(path: Path) -> np.ndarray | None:
    buf = np.fromfile(str(path), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def center_crop(rgb: np.ndarray, ratio: float) -> np.ndarray:
    h, w = rgb.shape[:2]
    ch = max(1, round(h * ratio))
    cw = max(1, round(w * ratio))
    y0 = (h - ch) // 2
    x0 = (w - cw) // 2
    return rgb[y0 : y0 + ch, x0 : x0 + cw]


def resize_square(rgb: np.ndarray) -> np.ndarray:
    return cv2.resize(rgb, (WORK_SIDE, WORK_SIDE), interpolation=cv2.INTER_AREA)


def color_features(rgb: np.ndarray) -> dict[str, np.ndarray]:
    small = resize_square(rgb)
    lab = cv2.cvtColor(small, cv2.COLOR_RGB2LAB).reshape(-1, 3).astype(np.float32)
    rng = np.random.default_rng(PIXEL_SEED)
    take = min(SAMPLE_PIXELS, lab.shape[0])
    idx = rng.choice(lab.shape[0], size=take, replace=False)
    samples = lab[idx]
    km = KMeans(n_clusters=K_COLORS, n_init=4, random_state=0).fit(samples)
    counts = np.bincount(km.labels_, minlength=K_COLORS).astype(np.float64)
    order = np.argsort(-counts)
    centers = km.cluster_centers_[order].astype(np.float64)
    weights = counts[order] / counts.sum()

    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    hist = cv2.calcHist([hsv], [0, 1], None, [36, 16], [0, 180, 0, 256]).astype(np.float64)
    hist /= max(hist.sum(), 1e-9)
    return {
        "centers": centers,
        "weights": weights,
        "hist": hist.reshape(-1),
        "lab_mean": lab.mean(axis=0),
        "lab_std": lab.std(axis=0),
    }


def color_emd(
    ca: np.ndarray, wa: np.ndarray, cb: np.ndarray, wb: np.ndarray
) -> float:
    diff = ca[:, None, :] - cb[None, :, :]
    dist = np.linalg.norm(diff, axis=2)
    d_ab = float((wa[:, None] * dist).min(axis=1).sum() / max(wa.sum(), 1e-9))
    d_ba = float((wb[:, None] * dist.T).min(axis=1).sum() / max(wb.sum(), 1e-9))
    return 0.5 * (d_ab + d_ba)


def hist_distance(h1: np.ndarray, h2: np.ndarray) -> float:
    coeff = float(np.sum(np.sqrt(np.clip(h1, 0, None) * np.clip(h2, 0, None))))
    return float(np.sqrt(max(0.0, 1.0 - coeff)))


def build_matrices(feats: list[dict[str, np.ndarray]]) -> tuple[np.ndarray, np.ndarray]:
    n = len(feats)
    emd = np.zeros((n, n), dtype=np.float64)
    bh = np.zeros((n, n), dtype=np.float64)
    for i in range(n):
        for j in range(i + 1, n):
            f_i, f_j = feats[i], feats[j]
            d = color_emd(f_i["centers"], f_i["weights"], f_j["centers"], f_j["weights"])
            b = hist_distance(f_i["hist"], f_j["hist"])
            emd[i, j] = emd[j, i] = d
            bh[i, j] = bh[j, i] = b
    return emd, bh


def normalize(matrix: np.ndarray) -> tuple[np.ndarray, float, float]:
    vals = matrix[np.triu_indices_from(matrix, k=1)]
    lo = float(vals.min())
    hi = float(vals.max())
    return (matrix - lo) / max(hi - lo, 1e-9), lo, hi


def evaluate(dist: np.ndarray, labels: list[str]) -> dict:
    n = len(labels)
    counts = Counter(labels)
    ranks: list[int] = []
    same_dists: list[float] = []
    other_dists: list[float] = []
    margins: list[float] = []
    rows: list[dict] = []
    for i in range(n):
        true = labels[i]
        if counts[true] < 2:
            continue
        best: dict[str, float] = {}
        for j in range(n):
            if j == i:
                continue
            lb = labels[j]
            d = float(dist[i, j])
            if lb not in best or d < best[lb]:
                best[lb] = d
        ranked = sorted(best.items(), key=lambda kv: kv[1])
        order = [lb for lb, _ in ranked]
        rank = order.index(true) + 1
        same_d = best[true]
        other_d = min(d for lb, d in best.items() if lb != true)
        ranks.append(rank)
        same_dists.append(same_d)
        other_dists.append(other_d)
        margins.append(other_d - same_d)
        rows.append(
            {
                "label": true,
                "rank": rank,
                "same_dist": round(same_d, 6),
                "best_other_dist": round(other_d, 6),
                "margin": round(other_d - same_d, 6),
                "top3": [{"label": lb, "dist": round(d, 6)} for lb, d in ranked[:3]],
            }
        )

    def rate(k: int) -> float:
        return float(np.mean([r <= k for r in ranks])) if ranks else float("nan")

    scores: list[float] = []
    truth: list[int] = []
    for i in range(n):
        for j in range(i + 1, n):
            truth.append(1 if labels[i] == labels[j] else 0)
            scores.append(-float(dist[i, j]))
    auc = (
        float(roc_auc_score(truth, scores)) if len(set(truth)) > 1 else float("nan")
    )

    return {
        "measurable_queries": len(ranks),
        "top1": rate(1),
        "top3": rate(3),
        "top5": rate(5),
        "pair_auc": auc,
        "same_dist_median": float(np.median(same_dists)) if same_dists else float("nan"),
        "other_dist_median": float(np.median(other_dists)) if other_dists else float("nan"),
        "margin_median": float(np.median(margins)) if margins else float("nan"),
        "margin_positive_rate": (
            float(np.mean([m > 0 for m in margins])) if margins else float("nan")
        ),
        "worst_queries": sorted(rows, key=lambda r: r["rank"], reverse=True)[:5],
    }


def focus_report(
    dist: np.ndarray, labels: list[str], names: list[str], target: str
) -> dict:
    idxs = [k for k, lb in enumerate(labels) if lb == target]
    out: dict = {"label": target, "images": [names[k] for k in idxs], "queries": []}
    for qi in idxs:
        best: dict[str, float] = {}
        for j in range(len(labels)):
            if j == qi:
                continue
            lb = labels[j]
            d = float(dist[qi, j])
            if lb not in best or d < best[lb]:
                best[lb] = d
        ranked = sorted(best.items(), key=lambda kv: kv[1])
        order = [lb for lb, _ in ranked]
        pos = order.index(target) + 1
        same_d = best[target]
        other_d = min(d for lb, d in best.items() if lb != target)
        out["queries"].append(
            {
                "image": names[qi],
                "rank_of_target": pos,
                "same_dist": round(same_d, 6),
                "best_other_label": ranked[1][0] if ranked[0][0] == target else ranked[0][0],
                "best_other_dist": round(other_d, 6),
                "margin": round(other_d - same_d, 6),
                "top5": [{"label": lb, "dist": round(d, 6)} for lb, d in ranked[:5]],
            }
        )
    return out


def main() -> int:
    rows = read_index()
    records: list[dict] = []
    missing: list[str] = []
    for row in rows:
        rel = row["新文件"].strip()
        path = LIB_ROOT / rel
        if not path.exists():
            missing.append(rel)
            continue
        records.append({"path": path, "name": rel, "label": row["款"].strip()})

    labels = [r["label"] for r in records]
    names = [r["name"] for r in records]
    counts = Counter(labels)

    print(f"图片 {len(records)} 张，款 {len(counts)} 个，缺失 {len(missing)} 张")
    print(f"多图款 {sum(1 for v in counts.values() if v >= 2)} 个，"
          f"单图款 {sum(1 for v in counts.values() if v == 1)} 个")
    if missing:
        print("缺失文件:", missing[:10])

    variants = {
        "full": lambda rgb: rgb,
        "center70": lambda rgb: center_crop(rgb, 0.70),
        "center50": lambda rgb: center_crop(rgb, 0.50),
    }

    report: dict = {
        "library": {
            "images": len(records),
            "labels": len(counts),
            "multi_image_labels": sum(1 for v in counts.values() if v >= 2),
            "single_image_labels": sum(1 for v in counts.values() if v == 1),
            "measurable_queries": sum(v for v in counts.values() if v >= 2),
            "missing_files": missing,
        },
        "params": {
            "work_side": WORK_SIDE,
            "k_colors": K_COLORS,
            "sample_pixels": SAMPLE_PIXELS,
            "focus_label": FOCUS_LABEL,
            "fusion_weight_emd": 0.6,
            "fusion_weight_hist": 0.4,
        },
        "variants": {},
    }

    for vname, transform in variants.items():
        feats: list[dict[str, np.ndarray]] = []
        bad: list[str] = []
        for rec in records:
            rgb = imread_rgb(rec["path"])
            if rgb is None:
                bad.append(rec["name"])
                feats.append(None)  # type: ignore[arg-type]
                continue
            feats.append(color_features(transform(rgb)))
        if bad:
            print(f"[{vname}] 解码失败 {len(bad)} 张: {bad[:5]}")

        valid_idx = [i for i, f in enumerate(feats) if f is not None]
        # 为简化，若有解码失败则整体跳过该变体
        if len(valid_idx) != len(feats):
            report["variants"][vname] = {"error": "decode_failed", "files": bad}
            continue

        emd, bh = build_matrices(feats)
        emd_n, emd_lo, emd_hi = normalize(emd)
        bh_n, bh_lo, bh_hi = normalize(bh)
        fused = 0.6 * emd_n + 0.4 * bh_n

        metrics = {
            "emd": evaluate(emd, labels),
            "hist": evaluate(bh, labels),
            "fused": evaluate(fused, labels),
        }
        report["variants"][vname] = {
            "scale": {
                "emd": [emd_lo, emd_hi],
                "hist": [bh_lo, bh_hi],
            },
            "metrics": metrics,
            "focus": {
                "emd": focus_report(emd, labels, names, FOCUS_LABEL),
                "hist": focus_report(bh, labels, names, FOCUS_LABEL),
                "fused": focus_report(fused, labels, names, FOCUS_LABEL),
            },
        }

        print(f"\n=== 变体 {vname} ===")
        for key in ("emd", "hist", "fused"):
            m = metrics[key]
            print(
                f"{key:6s} top1={m['top1']:.3f} top3={m['top3']:.3f} "
                f"top5={m['top5']:.3f} auc={m['pair_auc']:.3f} "
                f"same={m['same_dist_median']:.3f} other={m['other_dist_median']:.3f} "
                f"margin={m['margin_median']:.3f}"
            )
        f = report["variants"][vname]["focus"]["fused"]
        for q in f["queries"]:
            print(
                f"[108] {q['image']} rank={q['rank_of_target']} "
                f"same={q['same_dist']} other={q['best_other_dist']} "
                f"({q['best_other_label']}) margin={q['margin']}"
            )

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / "color_probe.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入 {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())