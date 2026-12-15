"""统计参考库图像的“边缘 vs 中心”颜色差异，判断是否普遍含背景/边框。

只读，不可变原图。用于解释为什么中心裁剪能提升颜色比对效果。
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import cv2
import numpy as np

LIB_ROOT = Path(
    r"C:\Users\欣宇\Desktop\华为ICT 张哲贤队\花砖库_编号版_20261119\花砖库_编号版_20261119"
)
SIDE = 400

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def imread_rgb(path: Path) -> np.ndarray | None:
    buf = np.fromfile(str(path), dtype=np.uint8)
    bgr = cv2.imdecode(buf, cv2.IMREAD_COLOR)
    if bgr is None:
        return None
    return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)


def ring_mask(h: int, w: int, frac: float) -> np.ndarray:
    mask = np.zeros((h, w), dtype=bool)
    t = max(1, round(min(h, w) * frac))
    mask[:t, :] = True
    mask[-t:, :] = True
    mask[:, :t] = True
    mask[:, -t:] = True
    return mask


def center_mask(h: int, w: int, frac: float) -> np.ndarray:
    mask = np.zeros((h, w), dtype=bool)
    ch = max(1, round(h * frac))
    cw = max(1, round(w * frac))
    y0 = (h - ch) // 2
    x0 = (w - cw) // 2
    mask[y0 : y0 + ch, x0 : x0 + cw] = True
    return mask


def lab_delta(rgb1: np.ndarray, rgb2: np.ndarray) -> float:
    a = cv2.cvtColor(rgb1.reshape(1, 1, 3).astype(np.uint8), cv2.COLOR_RGB2LAB)[0, 0].astype(np.float64)
    b = cv2.cvtColor(rgb2.reshape(1, 1, 3).astype(np.uint8), cv2.COLOR_RGB2LAB)[0, 0].astype(np.float64)
    return float(np.linalg.norm(a - b))


def stats_for(path: Path) -> dict | None:
    rgb = imread_rgb(path)
    if rgb is None:
        return None
    small = cv2.resize(rgb, (SIDE, SIDE), interpolation=cv2.INTER_AREA)
    h, w = small.shape[:2]
    border = small[ring_mask(h, w, 0.08)]
    center = small[center_mask(h, w, 0.60)]
    border_med = np.median(border, axis=0)
    center_med = np.median(center, axis=0)
    border_white = float(np.mean(np.all(border >= 232, axis=1)))
    hsv = cv2.cvtColor(small, cv2.COLOR_RGB2HSV)
    center_hsv = hsv[center_mask(h, w, 0.60)]
    sat = center_hsv[:, 1]
    return {
        "path": path,
        "delta_lab": lab_delta(border_med, center_med),
        "border_white_ratio": border_white,
        "center_sat_mean": float(sat.mean()),
        "center_sat_p10": float(np.percentile(sat, 10)),
        "size": (rgb.shape[1], rgb.shape[0]),
    }


def main() -> int:
    with (LIB_ROOT / "_索引.csv").open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    results = []
    for row in rows:
        rel = row["新文件"].strip()
        st = stats_for(LIB_ROOT / rel)
        if st is not None:
            st["label"] = row["款"].strip()
            st["name"] = rel
            results.append(st)

    deltas = np.array([r["delta_lab"] for r in results])
    whites = np.array([r["border_white_ratio"] for r in results])
    sats = np.array([r["center_sat_mean"] for r in results])
    print(f"图片 {len(results)} 张")
    print(
        f"边缘-中心 Lab 差异: 中位 {np.median(deltas):.1f}, p75 {np.percentile(deltas, 75):.1f}, "
        f"p90 {np.percentile(deltas, 90):.1f}, max {deltas.max():.1f}"
    )
    print(
        f"边缘≥98%白像素比例: 中位 {np.median(whites):.3f}, "
        f">10% 白的图 {int((whites > 0.10).sum())} 张"
    )
    print(
        f"中心饱和度均值: 中位 {np.median(sats):.1f}, <40 的图 {int((sats < 40).sum())} 张"
    )
    print("\n边缘差异最大的 8 张（背景/边框最明显）:")
    for r in sorted(results, key=lambda x: x["delta_lab"], reverse=True)[:8]:
        print(
            f"  {r['name']:32s} delta={r['delta_lab']:6.1f} "
            f"白边={r['border_white_ratio']:.2f} size={r['size']}"
        )
    print("\n款108:")
    for r in results:
        if r["label"] == "108":
            print(
                f"  {r['name']:32s} delta={r['delta_lab']:6.1f} "
                f"白边={r['border_white_ratio']:.2f} 中心饱和={r['center_sat_mean']:.1f} size={r['size']}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())