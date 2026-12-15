"""标准化几何校验：矩形、多边形、透视四点。

坐标约定（review.v1）：相对操作输入画布宽高的 [0,1] 浮点；
四点顺序左上/右上/右下/左下；图像坐标 y 向下。
严格拒绝自交、零面积、重复点与退化共线。
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .errors import GeometryValidationError

Point = tuple[float, float]
_EPS = 1e-12


def validate_point(value: Sequence[float], name: str = "point") -> Point:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise GeometryValidationError(f"{name} 必须为 [x, y]")
    x, y = value
    if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
        raise GeometryValidationError(f"{name} 坐标必须为数值")
    if isinstance(x, bool) or isinstance(y, bool):
        raise GeometryValidationError(f"{name} 坐标必须为数值")
    if not (math.isfinite(x) and math.isfinite(y)):
        raise GeometryValidationError(f"{name} 坐标必须有限")
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise GeometryValidationError(f"{name} 坐标必须位于 [0,1]", {"point": [x, y]})
    return (float(x), float(y))


def validate_rect(rect: object, name: str = "rect") -> dict[str, float]:
    if not isinstance(rect, dict):
        raise GeometryValidationError(f"{name} 必须为对象")
    if set(rect) != {"x", "y", "width", "height"}:
        raise GeometryValidationError(f"{name} 必须且仅含 x/y/width/height")
    values: dict[str, float] = {}
    for key, raw in rect.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw):
            raise GeometryValidationError(f"{name}.{key} 必须为有限数值")
        values[key] = float(raw)
    x, y, w, h = values["x"], values["y"], values["width"], values["height"]
    if w <= 0 or h <= 0:
        raise GeometryValidationError(f"{name} 宽高必须为正")
    if x < 0 or y < 0 or x + w > 1.0 + 1e-9 or y + h > 1.0 + 1e-9:
        raise GeometryValidationError(f"{name} 必须位于输入画布内", {"rect": values})
    return {
        "x": min(max(x, 0.0), 1.0),
        "y": min(max(y, 0.0), 1.0),
        "width": min(w, 1.0 - x),
        "height": min(h, 1.0 - y),
    }


def signed_area(points: Sequence[Point]) -> float:
    """Shoelace 有向面积。y 向下时 TL→TR→BR→BL 为正。"""
    area = 0.0
    n = len(points)
    for i in range(n):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _orientation(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def points_collinear(a: Point, b: Point, c: Point, eps: float = 1e-9) -> bool:
    return abs(_orientation(a, b, c)) <= eps


def _on_segment(a: Point, b: Point, p: Point) -> bool:
    return (
        min(a[0], b[0]) - _EPS <= p[0] <= max(a[0], b[0]) + _EPS
        and min(a[1], b[1]) - _EPS <= p[1] <= max(a[1], b[1]) + _EPS
    )


def segments_intersect(p1: Point, p2: Point, p3: Point, p4: Point) -> bool:
    """含共线重叠在内的线段相交判定（端点接触也算相交）。"""
    d1 = _orientation(p3, p4, p1)
    d2 = _orientation(p3, p4, p2)
    d3 = _orientation(p1, p2, p3)
    d4 = _orientation(p1, p2, p4)
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    ):
        return True
    if abs(d1) <= _EPS and _on_segment(p3, p4, p1):
        return True
    if abs(d2) <= _EPS and _on_segment(p3, p4, p2):
        return True
    if abs(d3) <= _EPS and _on_segment(p1, p2, p3):
        return True
    if abs(d4) <= _EPS and _on_segment(p1, p2, p4):
        return True
    return False


def has_self_intersection(points: Sequence[Point]) -> bool:
    n = len(points)
    for i in range(n):
        a1, a2 = points[i], points[(i + 1) % n]
        for j in range(i + 1, n):
            # 相邻边共享端点属正常拓扑，跳过
            if j == i or j == (i + 1) % n or (i == 0 and j == n - 1):
                continue
            b1, b2 = points[j], points[(j + 1) % n]
            if segments_intersect(a1, a2, b1, b2):
                return True
    return False


def validate_polygon(
    raw_points: object, name: str = "polygon", min_area: float = 1e-8
) -> list[Point]:
    if not isinstance(raw_points, (list, tuple)) or len(raw_points) < 3:
        raise GeometryValidationError(f"{name} 至少需要 3 个点")
    points = [validate_point(p, f"{name}[{i}]") for i, p in enumerate(raw_points)]
    if len(set(points)) != len(points):
        raise GeometryValidationError(f"{name} 含重复点")
    area = signed_area(points)
    if abs(area) < min_area:
        raise GeometryValidationError(f"{name} 面积为零或退化", {"signed_area": area})
    if has_self_intersection(points):
        raise GeometryValidationError(f"{name} 存在自交")
    n = len(points)
    for i in range(n):
        if points_collinear(points[i - 1], points[i], points[(i + 1) % n]):
            raise GeometryValidationError(f"{name} 含连续三点共线的退化顶点", {"index": i})
    return points


def validate_quad(raw_points: object, name: str = "source_quad") -> list[Point]:
    """透视四点：顺序 TL/TR/BR/BL，简单、凸、非零面积、任意三点不共线。"""
    if not isinstance(raw_points, (list, tuple)) or len(raw_points) != 4:
        raise GeometryValidationError(f"{name} 必须恰好 4 个点（左上/右上/右下/左下）")
    points = [validate_point(p, f"{name}[{i}]") for i, p in enumerate(raw_points)]
    if len(set(points)) != len(points):
        raise GeometryValidationError(f"{name} 含重复点")
    area = signed_area(points)
    if area <= 1e-8:
        raise GeometryValidationError(
            f"{name} 必须按左上/右上/右下/左下顺序且面积非零", {"signed_area": area}
        )
    if has_self_intersection(points):
        raise GeometryValidationError(f"{name} 存在自交")
    for i in range(4):
        if points_collinear(points[i - 1], points[i], points[(i + 1) % 4]):
            raise GeometryValidationError(f"{name} 存在三点共线", {"index": i})
    # 凸性：按给定顺序各转向叉积同号（面积已保证为正，故全部应为正）
    for i in range(4):
        if _orientation(points[i], points[(i + 1) % 4], points[(i + 2) % 4]) <= 0:
            raise GeometryValidationError(f"{name} 必须为凸四边形", {"index": i})
    return points


def denormalize(points: Sequence[Point], width: int, height: int) -> list[Point]:
    return [(x * width, y * height) for x, y in points]


def normalize(points: Sequence[Point], width: int, height: int) -> list[Point]:
    if width <= 0 or height <= 0:
        raise GeometryValidationError("画布宽高必须为正")
    return [(x / width, y / height) for x, y in points]