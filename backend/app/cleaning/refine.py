"""砖缝吸附与边缘支持度。

移植自清洗层 v1.1 的 ``src/seams.py``（``snap_line_grad`` / ``snap_quad_grad`` /
``edge_support``），用于把 VLM 或人工给出的粗四角吸附到真实砖缝上。

纯 numpy 实现，不读写文件；坐标一律为原图像素坐标，quad 顺序 TL/TR/BR/BL。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

__all__ = [
    "bilinear",
    "edge_support",
    "gradient_maps",
    "intersect",
    "snap_line_grad",
    "snap_quad_grad",
    "unit",
]


def bilinear(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """对二维/三维数组做双线性采样（坐标裁剪到图像范围）。"""
    h, w = arr.shape[:2]
    x = np.clip(xs, 0, w - 1.001)
    y = np.clip(ys, 0, h - 1.001)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    fx = (x - x0).astype(np.float32)
    fy = (y - y0).astype(np.float32)
    a00 = arr[y0, x0]
    a01 = arr[y0, x0 + 1]
    a10 = arr[y0 + 1, x0]
    a11 = arr[y0 + 1, x0 + 1]
    return (
        a00 * (1 - fx) * (1 - fy)
        + a01 * fx * (1 - fy)
        + a10 * (1 - fx) * fy
        + a11 * fx * fy
    )


def unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-9 else v


def intersect(
    l1: tuple[np.ndarray, np.ndarray], l2: tuple[np.ndarray, np.ndarray]
) -> np.ndarray:
    """两条直线（点 + 方向）求交。"""
    (p1, d1), (p2, d2) = l1, l2
    a = np.array([[d1[0], -d2[0]], [d1[1], -d2[1]]], dtype=np.float64)
    b = p2 - p1
    t, _ = np.linalg.solve(a, b)
    return p1 + t * d1


def gradient_maps(gray: np.ndarray):
    """中心差分梯度（与清洗层 seams.py 同口径）。"""
    g = gray.astype(np.float32)
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = (g[:, 2:] - g[:, :-2]) / 2.0
    gy[1:-1, :] = (g[2:, :] - g[:-2, :]) / 2.0
    return gx, gy


def snap_line_grad(
    gx: np.ndarray,
    gy: np.ndarray,
    p1: Sequence[float],
    p2: Sequence[float],
    *,
    radius: float = 40.0,
    angle_deg: float = 2.0,
    stations: int = 140,
    trim: float = 0.25,
) -> dict:
    """把一条粗线吸附到附近最强的直线梯度脊上。

    Score = 沿线 |dI/dn| 的截尾均值；长直砖缝优先于短图案边。
    """
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    length = float(np.linalg.norm(p2 - p1))
    if length < 10:
        raise ValueError("line too short")
    d = unit(p2 - p1)
    probes = np.arange(-radius, radius + 0.5, 1.0)
    ts = np.linspace(0.05, 0.95, stations) * length
    c = (p1 + p2) / 2.0

    def eval_angle(deg: float):
        theta = np.deg2rad(deg)
        dd = np.array(
            [
                d[0] * np.cos(theta) - d[1] * np.sin(theta),
                d[0] * np.sin(theta) + d[1] * np.cos(theta),
            ]
        )
        nn = np.array([-dd[1], dd[0]])
        base = c[None, :] + ts[:, None] * dd[None, :]
        pts = base[:, None, :] + probes[None, :, None] * nn[None, None, :]
        sx = pts[..., 0].ravel()
        sy = pts[..., 1].ravel()
        gx_s = bilinear(gx, sx, sy).reshape(len(ts), len(probes))
        gy_s = bilinear(gy, sx, sy).reshape(len(ts), len(probes))
        resp = np.abs(gx_s * nn[0] + gy_s * nn[1])

        scores = []
        for k in range(len(probes)):
            values = resp[:, k]
            kk = max(1, int(len(ts) * trim))
            part = np.partition(values, kk)[kk:]
            scores.append(part.mean())
        scores = np.array(scores)
        j = int(np.argmax(scores))
        return float(scores[j]), float(probes[j]), float(deg), dd, nn

    best = None
    for deg in np.arange(-angle_deg, angle_deg + 1e-9, 0.25):
        result = eval_angle(float(deg))
        if best is None or result[0] > best[0]:
            best = result
    deg0 = best[2]
    for deg in np.arange(deg0 - 0.25, deg0 + 0.25 + 1e-9, 0.05):
        result = eval_angle(float(deg))
        if result[0] > best[0]:
            best = result
    score, offset, deg, dd, nn = best
    centre = c + offset * nn
    return {
        "line": [
            [round(float(v), 2) for v in (centre - dd * length / 2)],
            [round(float(v), 2) for v in (centre + dd * length / 2)],
        ],
        "offset": round(offset, 2),
        "angle_deg": round(deg, 3),
        "score": round(float(score), 5),
        "length": round(length, 1),
    }


def snap_quad_grad(
    gx: np.ndarray, gy: np.ndarray, quad: Sequence[Sequence[float]], **kwargs
) -> dict:
    """对四条边分别吸附，再用直线交点重建四角。"""
    q = np.asarray(quad, dtype=np.float64)
    if q.shape != (4, 2):
        raise ValueError("quad must be 4x2")
    edges = [(0, 1), (1, 2), (2, 3), (3, 0)]
    snapped = []
    for a, b in edges:
        try:
            result = snap_line_grad(gx, gy, q[a], q[b], **kwargs)
        except ValueError as exc:
            result = {"line": [list(q[a]), list(q[b])], "error": str(exc)}
        snapped.append(result)
    lines = [
        (
            np.array(result["line"][0], dtype=np.float64),
            unit(np.array(result["line"][1], dtype=np.float64) - np.array(result["line"][0], dtype=np.float64)),
        )
        for result in snapped
    ]
    corners = []
    for i in range(4):
        try:
            corners.append(intersect(lines[(i - 1) % 4], lines[i]))
        except np.linalg.LinAlgError:
            corners.append(q[i])
    return {
        "quad": [[round(float(c), 2) for c in point] for point in corners],
        "edges": snapped,
    }


def edge_support(
    gx: np.ndarray,
    gy: np.ndarray,
    p1: Sequence[float],
    p2: Sequence[float],
    *,
    inward: Sequence[float] | None = None,
    stations: int = 120,
    band: float = 2.5,
    thresh: float = 0.015,
) -> dict:
    """边落在真实梯度脊上的比例（0..1），用于 QC 门控。"""
    p1 = np.asarray(p1, dtype=np.float64)
    p2 = np.asarray(p2, dtype=np.float64)
    length = float(np.linalg.norm(p2 - p1))
    if length < 10:
        return {"support": 0.0, "score": 0.0, "n": 0}
    direction = unit(p2 - p1)
    normal = (
        unit(np.asarray(inward, dtype=np.float64))
        if inward is not None
        else np.array([-direction[1], direction[0]])
    )
    ts = np.linspace(0.05, 0.95, stations) * length
    offsets = np.arange(-band, band + 0.001, 0.5)
    base = p1[None, :] + ts[:, None] * direction[None, :]
    points = base[:, None, :] + offsets[None, :, None] * normal[None, None, :]
    gx_values = bilinear(gx, points[..., 0].ravel(), points[..., 1].ravel()).reshape(
        len(ts), len(offsets)
    )
    gy_values = bilinear(gy, points[..., 0].ravel(), points[..., 1].ravel()).reshape(
        len(ts), len(offsets)
    )
    response = np.abs(gx_values * normal[0] + gy_values * normal[1]).max(axis=1)
    support = float((response > thresh).mean())
    k = max(1, int(stations * 0.2))
    score = float(np.partition(response, k)[k:].mean())
    return {"support": round(support, 3), "score": round(score, 5), "n": int(stations)}