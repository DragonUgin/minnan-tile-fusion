"""多砖标注工作台（独立工具，不改动旧四点校正工具）。

核心能力：
- 人工连续输入角点，角点总数强制为 4 的倍数；每 4 点自动生成一块砖；
- 在原图上点击砖的四边形即标记「值得清洗」，选中砖以蓝色半透明显示；
- 生成草稿预览：未透视裁切图 + 透视后的正方/长条成品；
- 人工复核后导出 annotation_dataset（JSON / CSV / 图片 / manifest）。

运行：python server.py [port]
默认：http://127.0.0.1:8795
"""

from __future__ import annotations

import base64
import contextlib
import csv
import hashlib
import io
import json
import math
import os
import re
import shutil
import threading
import uuid
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import numpy as np
from PIL import Image, ImageDraw, ImageOps

BASE = Path(__file__).resolve().parent
WEB_DIR = BASE / "web"
DATA_DIR = BASE / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
PREVIEW_DIR = DATA_DIR / "previews"
DRAFT_DIR = DATA_DIR / "drafts"
RUNS_DIR = DATA_DIR / "runs"
EXPORT_DIR = BASE / "annotation_dataset"

PORT = 8795
MAX_BODY = 200 * 1024 * 1024
LOCK = threading.Lock()
FILES: dict[str, dict] = {}
PREVIEWS: dict[str, dict] = {}

PATTERN_PALETTE = {
    "A": "#e5484d",
    "B": "#2f6fed",
    "C": "#2e9d63",
    "D": "#e08a1e",
    "E": "#7c4dff",
    "F": "#16a3a3",
}
DATASET_FINAL_SHAPES = {"auto", "square", "rect_2_1", "rect_1_2", "rect_custom"}


class AnnotationError(ValueError):
    """业务校验错误。"""


# ---------------------------------------------------------------------------
# 基础校验与几何
# ---------------------------------------------------------------------------


def _as_point(value) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise AnnotationError("角点必须是 [x, y] 数值对")
    try:
        x, y = float(value[0]), float(value[1])
    except (TypeError, ValueError) as exc:
        raise AnnotationError("角点必须是数值") from exc
    if not math.isfinite(x) or not math.isfinite(y):
        raise AnnotationError("角点坐标必须是有限数值")
    return x, y


def validate_points(
    points, width: int | None = None, height: int | None = None
) -> list[list[float]]:
    """校验角点集合；强制总点数为 4 的倍数。"""
    if not isinstance(points, list) or not points:
        raise AnnotationError("请先点选角点")
    if len(points) % 4 != 0:
        raise AnnotationError(
            f"总角点数必须为 4 的倍数（当前 {len(points)} 个，还差 {4 - len(points) % 4} 个）"
        )
    output: list[list[float]] = []
    for point in points:
        x, y = _as_point(point)
        if width is not None and not (0 <= x <= width):
            raise AnnotationError(f"角点 x 超出图像范围：{x}")
        if height is not None and not (0 <= y <= height):
            raise AnnotationError(f"角点 y 超出图像范围：{y}")
        output.append([round(x, 2), round(y, 2)])
    return output


def order_quad(points) -> list[list[float]]:
    """把任意顺序的 4 点整理为 TL → TR → BR → BL。"""
    if len(points) != 4:
        raise AnnotationError("每块砖必须正好 4 个角点")
    pts = [_as_point(point) for point in points]
    cx = sum(point[0] for point in pts) / 4
    cy = sum(point[1] for point in pts) / 4
    ordered = sorted(pts, key=lambda point: math.atan2(point[1] - cy, point[0] - cx))
    start = min(range(4), key=lambda i: ordered[i][0] + ordered[i][1])
    ordered = ordered[start:] + ordered[:start]
    return [[round(x, 2), round(y, 2)] for x, y in ordered]


def group_points(points) -> list[dict]:
    """按每 4 个连续点生成一块砖；允许不同砖的角点坐标重合。"""
    points = validate_points(points)
    bricks: list[dict] = []
    for index in range(0, len(points), 4):
        quad = order_quad(points[index : index + 4])
        bricks.append(
            {
                "brick_id": f"B{index // 4 + 1:03d}",
                "point_indices": [index, index + 1, index + 2, index + 3],
                "quad": quad,
            }
        )
    return bricks


def _side_lengths(quad: list[list[float]]) -> tuple[float, float]:
    top = math.dist(quad[0], quad[1])
    right = math.dist(quad[1], quad[2])
    bottom = math.dist(quad[2], quad[3])
    left = math.dist(quad[3], quad[0])
    return (top + bottom) / 2, (right + left) / 2


def suggest_shape(quad) -> str:
    """根据四边形长宽比给出建议形状。"""
    w, h = _side_lengths(order_quad(quad))
    ratio = w / max(h, 1e-6)
    if 0.85 <= ratio <= 1.15:
        return "square"
    if 1.7 <= ratio <= 2.3:
        return "rect_2_1"
    if 0.43 <= ratio <= 0.59:
        return "rect_1_2"
    return "rect_custom"


def _find_coeffs(dst, src):
    matrix = []
    for (dx, dy), (sx, sy) in zip(dst, src):
        matrix.append([dx, dy, 1, 0, 0, 0, -sx * dx, -sx * dy])
        matrix.append([0, 0, 0, dx, dy, 1, -sy * dx, -sy * dy])
    a = np.asarray(matrix, dtype=np.float64)
    b = np.asarray(src, dtype=np.float64).reshape(8)
    result = np.linalg.solve(a.T @ a, a.T @ b)
    return result.reshape(8)


def crop_quad(image: Image.Image, quad) -> tuple[Image.Image, list[int], list[int]]:
    """只裁切、不透视：外接矩形裁剪 + 四边形外透明。"""
    quad = order_quad(quad)
    width, height = image.size
    xs = [point[0] for point in quad]
    ys = [point[1] for point in quad]
    x0 = max(0, math.floor(min(xs)))
    y0 = max(0, math.floor(min(ys)))
    x1 = min(width, math.ceil(max(xs)))
    y1 = min(height, math.ceil(max(ys)))
    if x1 <= x0 or y1 <= y0:
        raise AnnotationError("四边形裁切区域为空")
    crop = image.crop((x0, y0, x1, y1)).convert("RGBA")
    mask = Image.new("L", (x1 - x0, y1 - y0), 0)
    ImageDraw.Draw(mask).polygon(
        [(round(x - x0, 2), round(y - y0, 2)) for x, y in quad], fill=255
    )
    crop.putalpha(mask)
    return crop, [x0, y0, x1, y1], [x0, y0]


def warp_quad(
    image: Image.Image, quad, shape: str = "auto"
) -> tuple[Image.Image, str, float]:
    """按人工四角做透视，输出正方形/长方形。"""
    quad = order_quad(quad)
    w0, h0 = _side_lengths(quad)
    w0 = max(w0, 1.0)
    h0 = max(h0, 1.0)
    ratio = w0 / h0
    selected = shape or "auto"
    if selected == "auto":
        if abs(ratio - 1) < 0.08:
            selected = "square"
        elif 1.7 <= ratio <= 2.3:
            selected = "rect_2_1"
        elif 0.43 <= ratio <= 0.59:
            selected = "rect_1_2"
        else:
            selected = "rect_custom"

    if selected == "square":
        side = int(max(64, min(3000, round((w0 + h0) / 2))))
        out_w = out_h = side
        final_ratio = 1.0
    elif selected == "rect_2_1":
        out_h = int(max(64, min(3000, round(h0))))
        out_w = int(max(64, min(3000, round(out_h * 2))))
        final_ratio = out_w / out_h
    elif selected == "rect_1_2":
        out_w = int(max(64, min(3000, round(w0))))
        out_h = int(max(64, min(3000, round(out_w * 2))))
        final_ratio = out_w / out_h
    else:
        out_w = int(max(64, min(3000, round(w0))))
        out_h = int(max(64, min(3000, round(h0))))
        final_ratio = out_w / out_h

    dst = [(0, 0), (out_w - 1, 0), (out_w - 1, out_h - 1), (0, out_h - 1)]
    try:
        coeffs = _find_coeffs(dst, quad)
        out = image.convert("RGB").transform(
            (out_w, out_h),
            Image.PERSPECTIVE,
            coeffs,
            Image.BICUBIC,
            fillcolor=(255, 255, 255),
        )
    except Exception as exc:
        raise AnnotationError(f"透视校正失败：{exc}") from exc
    return out, selected, round(float(final_ratio), 4)


# ---------------------------------------------------------------------------
# 数据组织
# ---------------------------------------------------------------------------


def build_bricks(points, meta_list=None) -> list[dict]:
    """由点集生成砖记录，合并客户端 meta。"""
    quads = group_points(points)
    meta = {}
    for item in meta_list or []:
        if isinstance(item, dict) and item.get("brick_id"):
            meta[str(item["brick_id"])] = item
    if meta_list:
        quads = [item for item in quads if item["brick_id"] in meta]
    bricks = []
    for item in quads:
        brick_id = item["brick_id"]
        old = meta.get(brick_id, {})
        quad = item["quad"]
        bricks.append(
            {
                "brick_id": brick_id,
                "point_indices": item.get("point_indices", []),
                "quad": quad,
                "worth_cleaning": bool(old.get("worth_cleaning", False)),
                "pattern_type": str(old.get("pattern_type", "")),
                "pattern_color": str(old.get("pattern_color", "")),
                "click_count": int(old.get("click_count", 0)),
                "final_shape": str(old.get("final_shape", "auto")),
                "review_status": str(old.get("review_status", "draft")),
                "notes": str(old.get("notes", "")),
                "suggested_shape": suggest_shape(quad),
            }
        )
    return bricks


def _safe_id(value: str) -> str:
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", str(value or "image"))
    return value[:120] or "image"


def _export_dir() -> Path:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    return EXPORT_DIR


# ---------------------------------------------------------------------------
# 预览与导出
# ---------------------------------------------------------------------------


def create_preview(image: Image.Image, image_id: str, points, meta_list=None) -> dict:
    bricks = build_bricks(points, meta_list)
    token = uuid.uuid4().hex[:12]
    folder = PREVIEW_DIR / token
    folder.mkdir(parents=True, exist_ok=True)
    result = []
    for brick in bricks:
        brick_id = brick["brick_id"]
        crop, bbox, offset = crop_quad(image, brick["quad"])
        crop_path = folder / f"{brick_id}_crop.png"
        crop.save(crop_path, "PNG")
        shape = brick["final_shape"]
        final, actual_shape, final_ratio = warp_quad(image, brick["quad"], shape)
        final_path = folder / f"{brick_id}_final.png"
        final.save(final_path, "PNG")
        result.append(
            {
                **brick,
                "final_shape": actual_shape,
                "final_aspect": final_ratio,
                "final_width": final.width,
                "final_height": final.height,
                "crop_bbox": bbox,
                "crop_offset": offset,
                "crop_url": f"/annotate/api/preview-file?token={token}&brick={brick_id}&kind=crop",
                "final_url": f"/annotate/api/preview-file?token={token}&brick={brick_id}&kind=final",
            }
        )
    PREVIEWS[token] = {
        "dir": folder,
        "bricks": {item["brick_id"]: item for item in result},
    }
    return {"preview_id": token, "bricks": result}


def _write_csv_append(
    path: Path,
    header: list[str],
    rows: list[dict],
    key_fields: list[str] | None = None,
) -> None:
    existing: list[dict] = []
    if path.exists():
        with open(path, "r", encoding="utf-8-sig", newline="") as handle:
            existing = list(csv.DictReader(handle))
    if not key_fields:
        key_fields = ["image_id" if "image_id" in header else header[0]]
    new_keys = {
        tuple(str(row.get(field, "")) for field in key_fields) for row in rows
    }
    existing = [
        row
        for row in existing
        if tuple(str(row.get(field, "")) for field in key_fields) not in new_keys
    ]
    existing.extend(rows)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        for row in existing:
            writer.writerow({name: row.get(name, "") for name in header})
    os.replace(tmp, path)


def export_dataset(
    image: Image.Image,
    image_id: str,
    source_name: str,
    points,
    meta_list=None,
    difficulty: str | None = None,
    source_sha256: str | None = None,
) -> dict:
    """复核通过后导出正式数据集。"""
    bricks = build_bricks(points, meta_list)
    statuses = {brick["review_status"] for brick in bricks}
    if "draft" in statuses:
        raise AnnotationError("还有砖未完成复核，请先通过或驳回")
    approved = [brick for brick in bricks if brick["review_status"] == "approved"]
    rejected = [brick for brick in bricks if brick["review_status"] == "rejected"]
    if not approved:
        raise AnnotationError("没有复核通过的砖，无法导出")

    root = _export_dir()
    image_id = _safe_id(image_id)
    ann_dir = root / "annotations"
    crop_dir = root / "crops" / image_id
    worth_dir = root / "worth" / image_id
    not_worth_dir = root / "not_worth" / image_id
    final_dir = root / "final" / image_id
    for folder in (ann_dir, crop_dir, worth_dir, not_worth_dir, final_dir):
        folder.mkdir(parents=True, exist_ok=True)

    exported: list[dict] = []
    now = datetime.now().isoformat(timespec="seconds")
    for brick in approved:
        brick_id = brick["brick_id"]
        crop, bbox, offset = crop_quad(image, brick["quad"])
        crop_path = crop_dir / f"{brick_id}_crop.png"
        crop.save(crop_path, "PNG")
        worth_rel = None
        if brick["worth_cleaning"]:
            worth_path = worth_dir / f"{brick_id}_crop.png"
            crop.save(worth_path, "PNG")
            worth_rel = str(worth_path.relative_to(root)).replace("\\", "/")
        else:
            worth_path = not_worth_dir / f"{brick_id}_crop.png"
            crop.save(worth_path, "PNG")
        final, final_shape, final_ratio = warp_quad(
            image, brick["quad"], brick["final_shape"]
        )
        final_path = final_dir / f"{brick_id}_{final_shape}.png"
        final.save(final_path, "PNG")
        record = {
            "brick_id": brick_id,
            "point_indices": brick.get("point_indices", []),
            "quad_raw": brick["quad"],
            "crop_bbox": bbox,
            "crop_offset": offset,
            "crop_image": str(crop_path.relative_to(root)).replace("\\", "/"),
            "worth_cleaning": brick["worth_cleaning"],
            "worth_cleaning_truth": brick["worth_cleaning"],
            "quad_truth": brick["quad"],
            "is_complete_truth": True,
            "final_shape_truth": (
                "square"
                if final_shape == "square"
                else "long"
                if final_shape in {"rect_2_1", "rect_1_2", "rect_custom"}
                else "unknown"
            ),
            "final_rect_truth": {
                "width": final.width,
                "height": final.height,
                "aspect": final_ratio,
            },
            "pattern_type": brick.get("pattern_type", ""),
            "pattern_color": brick.get("pattern_color", ""),
            "click_count": brick.get("click_count", 0),
            "selected_quad": brick["quad"],
            "is_complete": True,
            "final_shape": final_shape,
            "final_aspect": final_ratio,
            "final_width": final.width,
            "final_height": final.height,
            "final_image": str(final_path.relative_to(root)).replace("\\", "/"),
            "worth_crop": worth_rel,
            "review_status": brick["review_status"],
            "notes": brick["notes"],
        }
        exported.append(record)

    annotation = {
        "schema_version": "quad_annotation.v1",
        "image": {
            "image_id": image_id,
            "source_path": source_name,
            "source_sha256": source_sha256 or "",
            "width": image.width,
            "height": image.height,
            "difficulty": difficulty or "",
            "difficulty_truth": difficulty or "",
            "truth_version": "truth.v1",
        },
        "bricks": exported,
        "rejected_brick_ids": [brick["brick_id"] for brick in rejected],
        "exported_at": now,
    }
    (ann_dir / f"{image_id}.json").write_text(
        json.dumps(annotation, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    run_dir = RUNS_DIR / _safe_id(image_id)
    source_runs: list[dict] = []
    if run_dir.is_dir():
        for run_path in sorted(run_dir.glob("*.json")):
            try:
                source_runs.append(json.loads(run_path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
    exported_run_dir = root / "runs" / image_id
    exported_run_dir.mkdir(parents=True, exist_ok=True)
    for run in source_runs:
        run_id = _safe_id(str(run.get("run_id") or "UNKNOWN"))
        (exported_run_dir / f"{run_id}.json").write_text(
            json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    image_rows = [
        {
            "image_id": image_id,
            "source_name": source_name,
            "width": image.width,
            "height": image.height,
            "difficulty": difficulty or "",
            "exported_at": now,

            "brick_total": len(exported),
            "worth_count": sum(1 for item in exported if item["worth_cleaning"]),
            "not_worth_count": sum(
                1 for item in exported if not item["worth_cleaning"]
            ),
            "rejected_count": len(rejected),
            "run_count": len(source_runs),
        }
    ]
    _write_csv_append(
        root / "images.csv",
        [
            "image_id",
            "source_name",
            "width",
            "height",
            "difficulty",
            "exported_at",
            "brick_total",
            "worth_count",
            "not_worth_count",
            "rejected_count",
            "run_count",
        ],
        image_rows,
    )
    brick_rows = []
    for item in exported:
        brick_rows.append(
            {
                "image_id": image_id,
                "brick_id": item["brick_id"],
                "point_indices": json.dumps(item.get("point_indices", []), ensure_ascii=False),
                "quad_raw": json.dumps(item["quad_raw"], ensure_ascii=False),
                "crop_bbox": json.dumps(item["crop_bbox"], ensure_ascii=False),
                "worth_cleaning": str(item["worth_cleaning"]).lower(),
                "pattern_type": item.get("pattern_type", ""),
                "pattern_color": item.get("pattern_color", ""),
                "click_count": item.get("click_count", 0),
                "final_shape": item["final_shape"],
                "final_aspect": item["final_aspect"],
                "crop_image": item["crop_image"],
                "final_image": item["final_image"],
                "review_status": item["review_status"],
                "notes": item["notes"],
            }
        )
    _write_csv_append(
        root / "bricks.csv",
        [
            "image_id",
            "brick_id",
            "point_indices",
            "quad_raw",
            "crop_bbox",
            "worth_cleaning",
            "pattern_type",
            "pattern_color",
            "click_count",
            "final_shape",
            "final_aspect",
            "crop_image",
            "final_image",
            "review_status",
            "notes",
        ],
        brick_rows,
    )

    run_rows = []
    for run in source_runs:
        run_rows.append(
            {
                "image_id": image_id,
                "run_id": run.get("run_id", ""),
                "run_batch_id": run.get("run_batch_id", ""),
                "model": run.get("model", ""),
                "thinking_enabled": run.get("thinking_enabled", ""),
                "prompt_version": run.get("prompt_version", ""),
                "seed": run.get("seed", ""),
                "run_type": run.get("run_type", ""),
            }
        )
    _write_csv_append(
        root / "runs.csv",
        ["image_id", "run_id", "run_batch_id", "model", "thinking_enabled", "prompt_version", "seed", "run_type"],
        run_rows,
    )

    matrix = build_run_matrix(image_id)
    matrix_rows = []
    for group in matrix.get("groups", []):
        for run in group.get("runs", []):
            matrix_rows.append(_run_matrix_row(image_id, run))
    _write_csv_append(
        root / "run_matrix.csv",
        RUN_MATRIX_FIELDS,
        matrix_rows,
        key_fields=["image_id", "run_id", "brick_id"],
    )

    manifest_path = root / "manifest.json"
    manifest = {"version": "1.0", "updated_at": now, "images": []}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
    manifest["version"] = "1.0"
    manifest["updated_at"] = now
    manifest["images"] = [
        item for item in manifest.get("images", []) if item.get("image_id") != image_id
    ]
    manifest["images"].append(
        {
            "image_id": image_id,
            "source_name": source_name,
            "width": image.width,
            "height": image.height,
            "exported_at": now,
            "brick_count": len(exported),
            "worth_count": sum(1 for item in exported if item["worth_cleaning"]),
            "rejected_count": len(rejected),
            "run_count": len(source_runs),
            "annotation": f"annotations/{image_id}.json",
        }
    )
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    return {
        "ok": True,
        "image_id": image_id,
        "exported": len(exported),
        "rejected": len(rejected),
        "root": str(root),
    }


# ---------------------------------------------------------------------------
# 草稿与文件
# ---------------------------------------------------------------------------


def _draft_path(image_id: str) -> Path:
    return DRAFT_DIR / f"{_safe_id(image_id)}.json"


def save_draft(image_id: str, payload: dict) -> dict:
    DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    data = {
        "image_id": image_id,
        "points": payload.get("points", []),
        "bricks": payload.get("bricks", []),
        "difficulty": payload.get("difficulty", ""),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    _draft_path(image_id).write_text(
        json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {"ok": True}


def load_draft(image_id: str) -> dict:
    path = _draft_path(image_id)
    if not path.exists():
        return {"draft": None}
    try:
        return {"draft": json.loads(path.read_text(encoding="utf-8"))}
    except (OSError, json.JSONDecodeError):
        return {"draft": None}


def _run_dir(image_id: str) -> Path:
    return RUNS_DIR / _safe_id(image_id)


def save_run(payload: dict) -> dict:
    image_id = str(payload.get("image_id") or "")
    run = payload.get("run") if isinstance(payload.get("run"), dict) else payload
    run_id = str(run.get("run_id") or "")
    if not image_id or not run_id:
        raise AnnotationError("run 必须包含 image_id 和 run_id")
    if not re.fullmatch(r"[A-Za-z0-9_.:@-]{1,128}", run_id):
        raise AnnotationError("run_id 含非法字符")
    run = dict(run)
    run["image_id"] = image_id
    run.setdefault("received_at", datetime.now().isoformat(timespec="seconds"))
    folder = _run_dir(image_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{_safe_id(run_id)}.json"
    if path.exists():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing == run:
            return {"ok": True, "run_id": run_id, "duplicate": True}
        raise AnnotationError("run_id 已存在且内容不同")
    path.write_text(json.dumps(run, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "run_id": run_id, "duplicate": False}


def list_runs(image_id: str) -> dict:
    folder = _run_dir(image_id)
    if not folder.is_dir():
        return {"runs": []}
    runs = []
    for path in sorted(folder.glob("*.json")):
        try:
            runs.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            continue
    return {"runs": runs}


def compare_runs(image_id: str, brick_id: str | None = None) -> dict:
    truth = _load_truth(image_id)
    width, height = _truth_size(truth, image_id)
    bricks = truth.get("bricks") or []
    target = next(
        (brick for brick in bricks if brick.get("brick_id") == brick_id),
        bricks[0] if bricks else None,
    )
    runs = list_runs(image_id)["runs"]
    enriched = [
        {
            **run,
            "metrics": evaluate_run(truth, run, width, height, brick_id=brick_id),
        }
        for run in runs
    ]
    return {
        "image_id": image_id,
        "brick_id": brick_id or (target or {}).get("brick_id"),
        "truth": target,
        "runs": enriched,
        "matrix": build_run_matrix(image_id, brick_id),
    }


# ---------------------------------------------------------------------------
# 运行评测指标
# ---------------------------------------------------------------------------


RUN_MATRIX_FIELDS = [
    "image_id",
    "run_batch_id",
    "run_id",
    "brick_id",
    "model",
    "thinking_enabled",
    "iou_vlm",
    "corner_error_px",
    "iou_snap",
    "corner_error_snap_px",
    "final_shape_pred",
    "final_shape_truth",
    "shape_correct",
    "aspect_pred",
    "aspect_truth",
    "aspect_error",
    "difficulty_pred",
    "difficulty_truth",
    "difficulty_correct",
    "selection_precision",
    "selection_recall",
    "selection_f1",
    "needs_review",
]


def _polygon_area(poly) -> float:
    if not poly or len(poly) < 3:
        return 0.0
    total = 0.0
    for index, point in enumerate(poly):
        nxt = poly[(index + 1) % len(poly)]
        total += float(point[0]) * float(nxt[1]) - float(nxt[0]) * float(point[1])
    return abs(total) / 2.0


def _convex_hull(points) -> list[tuple[float, float]]:
    unique = sorted({(float(point[0]), float(point[1])) for point in points})
    if len(unique) <= 2:
        return unique

    def cross(origin, first, second):
        return (first[0] - origin[0]) * (second[1] - origin[1]) - (
            first[1] - origin[1]
        ) * (second[0] - origin[0])

    lower: list[tuple[float, float]] = []
    for point in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper: list[tuple[float, float]] = []
    for point in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return lower[:-1] + upper[:-1]


def _segment_intersection(first, second, edge_a, edge_b):
    x1, y1 = first
    x2, y2 = second
    x3, y3 = edge_a
    x4, y4 = edge_b
    denominator = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denominator) < 1e-12:
        return x2, y2
    t = ((x1 - x3) * (y3 - y4) - (y1 - y3) * (x3 - x4)) / denominator
    return x1 + t * (x2 - x1), y1 + t * (y2 - y1)


def _clip_polygon(subject, clip) -> list[tuple[float, float]]:
    """Sutherland–Hodgman 凸多边形裁剪。"""
    output = [(float(point[0]), float(point[1])) for point in subject]
    window = [(float(point[0]), float(point[1])) for point in clip]
    if not output or len(window) < 3:
        return []
    signed = sum(
        window[index][0] * window[(index + 1) % len(window)][1]
        - window[(index + 1) % len(window)][0] * window[index][1]
        for index in range(len(window))
    )
    if signed < 0:
        window.reverse()
    for index in range(len(window)):
        if not output:
            break
        edge_a = window[index]
        edge_b = window[(index + 1) % len(window)]
        source = output
        output = []
        previous = source[-1]

        def inside(point, edge_a=edge_a, edge_b=edge_b) -> bool:
            return (
                (edge_b[0] - edge_a[0]) * (point[1] - edge_a[1])
                - (edge_b[1] - edge_a[1]) * (point[0] - edge_a[0])
            ) >= 0

        for current in source:
            if inside(current):
                if not inside(previous):
                    output.append(_segment_intersection(previous, current, edge_a, edge_b))
                output.append(current)
            elif inside(previous):
                output.append(_segment_intersection(previous, current, edge_a, edge_b))
            previous = current
    return output


def quad_iou(first, second) -> float:
    """两个四边形（自动取凸包）的 IoU。"""
    hull_a = _convex_hull(first)
    hull_b = _convex_hull(second)
    if len(hull_a) < 3 or len(hull_b) < 3:
        return 0.0
    intersection_area = _polygon_area(_clip_polygon(hull_a, hull_b))
    union = _polygon_area(hull_a) + _polygon_area(hull_b) - intersection_area
    if union <= 1e-9:
        return 0.0
    return max(0.0, min(1.0, intersection_area / union))


def _quad_mean_distance(first, second) -> float:
    ordered_a = order_quad(first)
    ordered_b = order_quad(second)
    total = sum(math.dist(a, b) for a, b in zip(ordered_a, ordered_b))
    return total / 4.0


def _to_pixel_quad(quad, width, height):
    """把可能是 0-1 归一化的四边形换算为原图像素坐标。"""
    if not isinstance(quad, (list, tuple)) or len(quad) != 4:
        return None
    points: list[tuple[float, float]] = []
    for point in quad:
        if not isinstance(point, (list, tuple)) or len(point) != 2:
            return None
        try:
            x, y = float(point[0]), float(point[1])
        except (TypeError, ValueError):
            return None
        if not math.isfinite(x) or not math.isfinite(y):
            return None
        points.append((x, y))
    if not all(0.0 <= x <= 1.5 and 0.0 <= y <= 1.5 for x, y in points):
        return [[round(x, 3), round(y, 3)] for x, y in points]
    scale_x = float(width or 1)
    scale_y = float(height or 1)
    return [[round(x * scale_x, 3), round(y * scale_y, 3)] for x, y in points]


def _stage_quad(stage, *keys):
    if not isinstance(stage, dict):
        return None
    for key in keys:
        value = stage.get(key)
        if (
            isinstance(value, list)
            and len(value) == 4
            and all(isinstance(point, (list, tuple)) and len(point) == 2 for point in value)
        ):
            return value
        if isinstance(value, list):
            for item in value:
                if (
                    isinstance(item, (list, tuple))
                    and len(item) == 4
                    and all(
                        isinstance(point, (list, tuple)) and len(point) == 2
                        for point in item
                    )
                ):
                    return item
    return None


def _selected_ids(*stages):
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        for key in ("selected_brick_ids", "selected_bricks", "bricks"):
            value = stage.get(key)
            if not isinstance(value, list):
                continue
            identifiers: list[str] = []
            for item in value:
                if isinstance(item, str):
                    identifiers.append(item)
                elif isinstance(item, dict) and item.get("brick_id"):
                    identifiers.append(str(item["brick_id"]))
            if identifiers:
                return identifiers
    return None


def _truth_brick(record: dict) -> dict:
    record = record if isinstance(record, dict) else {}
    raw_quad = record.get("quad_truth") or record.get("quad") or []
    quad: list[list[float]] = []
    if isinstance(raw_quad, list) and len(raw_quad) == 4:
        try:
            quad = order_quad(raw_quad)
        except AnnotationError:
            quad = []
    shape_truth = record.get("final_shape_truth")
    if not shape_truth:
        shape = str(record.get("final_shape") or "auto")
        if shape == "auto" and quad:
            shape = suggest_shape(quad)
        shape_truth = (
            "square"
            if shape == "square"
            else "long"
            if shape in {"rect_2_1", "rect_1_2", "rect_custom"}
            else "unknown"
        )
    rect_truth = record.get("final_rect_truth")
    if not isinstance(rect_truth, dict) or not rect_truth.get("aspect"):
        if quad:
            width, height = _side_lengths(quad)
            rect_truth = {
                "width": round(width, 2),
                "height": round(height, 2),
                "aspect": round(width / max(height, 1e-6), 4),
            }
        else:
            rect_truth = {}
    return {
        "brick_id": str(record.get("brick_id") or ""),
        "quad_truth": quad,
        "worth_cleaning_truth": bool(
            record.get("worth_cleaning_truth", record.get("worth_cleaning", False))
        ),
        "is_complete_truth": bool(record.get("is_complete_truth", True)),
        "final_shape_truth": shape_truth,
        "final_rect_truth": rect_truth,
    }


def _load_truth(image_id: str) -> dict:
    safe = _safe_id(image_id)
    annotation_path = EXPORT_DIR / "annotations" / f"{safe}.json"
    if annotation_path.is_file():
        try:
            annotation = json.loads(annotation_path.read_text(encoding="utf-8"))
            image = annotation.get("image") or {}
            return {
                "image_id": safe,
                "difficulty": image.get("difficulty_truth")
                or image.get("difficulty")
                or "",
                "width": image.get("width"),
                "height": image.get("height"),
                "bricks": [
                    _truth_brick(item) for item in annotation.get("bricks") or []
                ],
                "source": "annotation",
            }
        except (OSError, json.JSONDecodeError):
            pass
    draft = load_draft(image_id).get("draft") or {}
    return {
        "image_id": safe,
        "difficulty": draft.get("difficulty") or "",
        "width": None,
        "height": None,
        "bricks": [_truth_brick(item) for item in draft.get("bricks") or []],
        "source": "draft",
    }


def _image_size(image_id: str) -> tuple[int | None, int | None]:
    with LOCK:
        item = FILES.get(image_id)
    if item:
        return item.get("width"), item.get("height")
    return None, None


def _truth_size(truth: dict, image_id: str) -> tuple[int | None, int | None]:
    width = truth.get("width")
    height = truth.get("height")
    if not width or not height:
        file_width, file_height = _image_size(image_id)
        width = width or file_width
        height = height or file_height
    if (not width or not height) and truth.get("bricks"):
        max_x = max(
            (
                point[0]
                for brick in truth["bricks"]
                for point in brick.get("quad_truth") or []
            ),
            default=0,
        )
        max_y = max(
            (
                point[1]
                for brick in truth["bricks"]
                for point in brick.get("quad_truth") or []
            ),
            default=0,
        )
        width = width or max_x or None
        height = height or max_y or None
    return width, height


def evaluate_run(truth, run, width=None, height=None, brick_id=None) -> dict:
    """按 truth.v1 评测一次 run；缺字段时跳过对应指标。"""
    run = run if isinstance(run, dict) else {}
    stages = run.get("stages") if isinstance(run.get("stages"), dict) else {}
    bricks = truth.get("bricks") or []
    by_id = {brick["brick_id"]: brick for brick in bricks if brick.get("brick_id")}
    target_id = str(run.get("brick_id") or brick_id or "") or None
    target = by_id.get(target_id)
    if target is None and len(bricks) == 1:
        target = bricks[0]
    metrics: dict = {"brick_id": target.get("brick_id") if target else target_id}

    if target and target.get("quad_truth"):
        truth_quad = target["quad_truth"]
        vlm = stages.get("vlm_locate") or {}
        snap = stages.get("cv_snap") or {}
        warp = stages.get("warp") or {}
        raw_quad = _to_pixel_quad(
            _stage_quad(vlm, "quad_raw_pred", "quads_raw_pred"), width, height
        )
        snapped_quad = _to_pixel_quad(
            _stage_quad(snap, "quad_snapped_pred", "quad_snapped", "refined"),
            width,
            height,
        )
        if raw_quad:
            metrics["corner_error_px"] = round(
                _quad_mean_distance(raw_quad, truth_quad), 3
            )
            metrics["iou_vlm"] = round(quad_iou(raw_quad, truth_quad), 4)
        if snapped_quad:
            metrics["corner_error_snap_px"] = round(
                _quad_mean_distance(snapped_quad, truth_quad), 3
            )
            metrics["iou_snap"] = round(quad_iou(snapped_quad, truth_quad), 4)
        shape_pred = warp.get("final_shape_pred")
        if shape_pred:
            shape_pred = "square" if str(shape_pred) == "square" else "long"
            shape_truth = target.get("final_shape_truth") or "unknown"
            metrics["final_shape_pred"] = shape_pred
            metrics["final_shape_truth"] = shape_truth
            metrics["shape_correct"] = shape_pred == shape_truth
        rect_pred = (
            warp.get("final_rect_pred")
            if isinstance(warp.get("final_rect_pred"), dict)
            else {}
        )
        rect_truth = target.get("final_rect_truth") or {}
        if rect_pred.get("aspect") and rect_truth.get("aspect"):
            pred_aspect = float(rect_pred["aspect"])
            truth_aspect = float(rect_truth["aspect"])
            metrics["aspect_pred"] = round(pred_aspect, 4)
            metrics["aspect_truth"] = round(truth_aspect, 4)
            metrics["aspect_error"] = round(
                abs(pred_aspect - truth_aspect) / max(truth_aspect, 1e-6), 4
            )
        qc = stages.get("qc") or {}
        if "needs_review" in qc:
            metrics["needs_review"] = bool(qc.get("needs_review"))

    precheck = stages.get("precheck") or {}
    difficulty_pred = precheck.get("difficulty_pred") or run.get("difficulty_pred")
    difficulty_truth = truth.get("difficulty") or ""
    if difficulty_pred:
        metrics["difficulty_pred"] = str(difficulty_pred).upper()
        metrics["difficulty_truth"] = str(difficulty_truth).upper()
        metrics["difficulty_correct"] = (
            metrics["difficulty_pred"] == metrics["difficulty_truth"]
        )

    selected = _selected_ids(stages.get("vlm_locate") or {}, stages.get("cv_snap") or {})
    if selected is not None and bricks:
        truth_worth = {
            brick["brick_id"]
            for brick in bricks
            if brick.get("worth_cleaning_truth")
        }
        selected_set = set(selected)
        hit = selected_set & truth_worth
        precision = len(hit) / len(selected_set) if selected_set else 0.0
        recall = len(hit) / len(truth_worth) if truth_worth else 0.0
        metrics["selected_brick_ids"] = sorted(selected_set)
        metrics["selection_precision"] = round(precision, 4)
        metrics["selection_recall"] = round(recall, 4)
        metrics["selection_f1"] = (
            round(2 * precision * recall / (precision + recall), 4)
            if precision + recall
            else 0.0
        )
    return metrics


def _mean_value(items, key):
    values = [
        item[key]
        for item in items
        if isinstance(item.get(key), (int, float)) and not isinstance(item.get(key), bool)
    ]
    return round(sum(values) / len(values), 4) if values else None


def _accuracy(items, key):
    values = [item[key] for item in items if isinstance(item.get(key), bool)]
    return round(sum(1 for value in values if value) / len(values), 4) if values else None


def build_run_matrix(image_id: str, brick_id: str | None = None) -> dict:
    """按 run_batch_id 分组，输出每个 run 的分步指标。"""
    truth = _load_truth(image_id)
    width, height = _truth_size(truth, image_id)
    groups: dict[str, list[dict]] = {}
    for run in list_runs(image_id)["runs"]:
        batch = str(run.get("run_batch_id") or "未分批")
        metrics = evaluate_run(truth, run, width, height, brick_id=brick_id)
        groups.setdefault(batch, []).append(
            {
                "run_id": run.get("run_id"),
                "run_batch_id": batch,
                "run_type": run.get("run_type"),
                "model": run.get("model"),
                "thinking_enabled": run.get("thinking_enabled"),
                "prompt_version": run.get("prompt_version"),
                "seed": run.get("seed"),
                **metrics,
            }
        )
    output_groups = []
    for batch in sorted(groups):
        runs = sorted(groups[batch], key=lambda item: str(item.get("run_id") or ""))
        output_groups.append(
            {
                "run_batch_id": batch,
                "summary": {
                    "run_count": len(runs),
                    "mean_iou_snap": _mean_value(runs, "iou_snap"),
                    "mean_corner_error_snap_px": _mean_value(
                        runs, "corner_error_snap_px"
                    ),
                    "mean_iou_vlm": _mean_value(runs, "iou_vlm"),
                    "mean_corner_error_px": _mean_value(runs, "corner_error_px"),
                    "shape_accuracy": _accuracy(runs, "shape_correct"),
                    "difficulty_accuracy": _accuracy(runs, "difficulty_correct"),
                    "mean_selection_f1": _mean_value(runs, "selection_f1"),
                },
                "runs": runs,
            }
        )
    return {
        "image_id": _safe_id(image_id),
        "brick_id": brick_id,
        "difficulty": truth.get("difficulty"),
        "width": width,
        "height": height,
        "truth_source": truth.get("source"),
        "truth_bricks": truth.get("bricks") or [],
        "groups": output_groups,
    }


def _run_matrix_row(image_id: str, run: dict) -> dict:
    row = {"image_id": image_id}
    for field in RUN_MATRIX_FIELDS:
        if field == "image_id":
            continue
        value = run.get(field, "")
        if isinstance(value, bool):
            value = str(value).lower()
        elif isinstance(value, (list, dict)):
            value = json.dumps(value, ensure_ascii=False)
        row[field] = "" if value is None else value
    return row


# ---------------------------------------------------------------------------
# 正式导出数据管理（annotation_dataset 的增删改查）
# ---------------------------------------------------------------------------


def _annotation_path(image_id: str) -> Path:
    return _export_dir() / "annotations" / f"{_safe_id(image_id)}.json"


def _original_image_path(image_id: str) -> Path | None:
    safe = _safe_id(image_id)
    for suffix in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        path = UPLOAD_DIR / f"{safe}{suffix}"
        if path.is_file():
            return path
    return None


def _load_original_image(image_id: str) -> Image.Image:
    path = _original_image_path(image_id)
    if path is None:
        raise AnnotationError("原图不存在（data/uploads），无法重算裁切/成品")
    try:
        return ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    except Exception as exc:
        raise AnnotationError(f"原图读取失败：{exc}") from exc


def _write_json_atomic(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _write_csv_replace(path: Path, header: list[str], rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({name: row.get(name, "") for name in header})
    os.replace(tmp, path)


def _read_annotation(image_id: str) -> dict:
    path = _annotation_path(image_id)
    if not path.is_file():
        raise AnnotationError("正式导出不存在")
    try:
        annotation = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AnnotationError("正式导出损坏，无法读取") from exc
    if not isinstance(annotation, dict):
        raise AnnotationError("正式导出格式错误")
    return annotation


def _brick_quad_for_ui(brick: dict) -> list[list[float]]:
    raw = (
        brick.get("quad_truth")
        or brick.get("quad_raw")
        or brick.get("selected_quad")
        or []
    )
    if isinstance(raw, list) and len(raw) == 4:
        try:
            return order_quad(raw)
        except AnnotationError:
            return []
    return []


def _asset_url(image_id: str, brick_id: str, kind: str) -> str:
    return (
        "/annotate/api/dataset/asset?"
        f"image_id={quote(_safe_id(image_id), safe='')}"
        f"&brick_id={quote(str(brick_id), safe='')}&kind={quote(kind, safe='')}"
    )


def _dataset_image_summary(annotation: dict) -> dict:
    image = annotation.get("image") or {}
    image_id = _safe_id(str(image.get("image_id") or ""))
    bricks = annotation.get("bricks") or []
    difficulty = image.get("difficulty_truth") or image.get("difficulty") or ""
    return {
        "image_id": image_id,
        "source_name": image.get("source_path") or image_id,
        "width": image.get("width") or 0,
        "height": image.get("height") or 0,
        "difficulty": difficulty,
        "brick_count": len(bricks),
        "worth_count": sum(1 for item in bricks if item.get("worth_cleaning")),
        "rejected_count": len(annotation.get("rejected_brick_ids") or []),
        "exported_at": annotation.get("exported_at") or "",
        "has_image": _original_image_path(image_id) is not None,
        "image_url": f"/annotate/api/dataset/image-file?image_id={quote(image_id, safe='')}",
        "thumb_url": f"/annotate/api/dataset/image-file?image_id={quote(image_id, safe='')}&thumb=1",
    }


def list_dataset_images(keyword: str = "", difficulty: str = "") -> dict:
    root = _export_dir() / "annotations"
    items: list[dict] = []
    if root.is_dir():
        for path in sorted(root.glob("*.json")):
            try:
                annotation = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(annotation, dict):
                continue
            summary = _dataset_image_summary(annotation)
            if not summary["image_id"]:
                continue
            keyword_text = keyword.strip().lower()
            if keyword_text and keyword_text not in summary["image_id"].lower() and keyword_text not in str(
                summary["source_name"]
            ).lower():
                continue
            if difficulty and summary["difficulty"] != difficulty:
                continue
            items.append(summary)
    items.sort(key=lambda item: str(item.get("exported_at") or ""), reverse=True)
    return {"images": items, "total": len(items)}


def get_dataset_image(image_id: str) -> dict:
    annotation = _read_annotation(image_id)
    image = dict(annotation.get("image") or {})
    safe = _safe_id(str(image.get("image_id") or image_id))
    image["image_id"] = safe
    image["has_image"] = _original_image_path(safe) is not None
    image["image_url"] = f"/annotate/api/dataset/image-file?image_id={quote(safe, safe='')}"
    image["thumb_url"] = f"/annotate/api/dataset/image-file?image_id={quote(safe, safe='')}&thumb=1"
    bricks = []
    for brick in annotation.get("bricks") or []:
        if not isinstance(brick, dict):
            continue
        brick_id = str(brick.get("brick_id") or "")
        enriched = dict(brick)
        enriched["quad"] = _brick_quad_for_ui(brick)
        enriched["asset_urls"] = {
            "crop": _asset_url(safe, brick_id, "crop"),
            "final": _asset_url(safe, brick_id, "final"),
            "worth": _asset_url(safe, brick_id, "worth"),
        }
        bricks.append(enriched)
    return {
        "schema_version": annotation.get("schema_version") or "quad_annotation.v1",
        "image": image,
        "bricks": bricks,
        "rejected_brick_ids": annotation.get("rejected_brick_ids") or [],
        "exported_at": annotation.get("exported_at") or "",
        "updated_at": annotation.get("updated_at") or "",
    }


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return default if value is None else bool(value)


def _coerce_int(value, default: int = 0) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def _next_dataset_brick_id(annotation: dict) -> str:
    maximum = 0
    for brick in annotation.get("bricks") or []:
        match = re.fullmatch(r"B(\d+)", str(brick.get("brick_id") or ""))
        if match:
            maximum = max(maximum, int(match.group(1)))
    return f"B{maximum + 1:03d}"


def _find_dataset_brick(annotation: dict, brick_id: str) -> dict:
    for brick in annotation.get("bricks") or []:
        if str(brick.get("brick_id") or "") == brick_id:
            return brick
    raise AnnotationError("砖不存在")


def _make_dataset_brick(
    image: Image.Image,
    image_id: str,
    brick_id: str,
    quad: list[list[float]],
    meta: dict,
) -> dict:
    root = _export_dir()
    safe = _safe_id(image_id)
    quad = order_quad(quad)
    crop, bbox, offset = crop_quad(image, quad)
    crop_dir = root / "crops" / safe
    crop_dir.mkdir(parents=True, exist_ok=True)
    crop_path = crop_dir / f"{brick_id}_crop.png"
    crop.save(crop_path, "PNG")

    worth = _coerce_bool(meta.get("worth_cleaning"), False)
    worth_dir = root / ("worth" if worth else "not_worth") / safe
    worth_dir.mkdir(parents=True, exist_ok=True)
    worth_path = worth_dir / f"{brick_id}_crop.png"
    crop.save(worth_path, "PNG")
    worth_rel = (
        str(worth_path.relative_to(root)).replace("\\", "/") if worth else None
    )

    final_shape = str(meta.get("final_shape") or "auto")
    if final_shape not in DATASET_FINAL_SHAPES:
        raise AnnotationError("最终形状不合法")
    final, actual_shape, final_ratio = warp_quad(image, quad, final_shape)
    final_dir = root / "final" / safe
    final_dir.mkdir(parents=True, exist_ok=True)
    final_path = final_dir / f"{brick_id}_{actual_shape}.png"
    final.save(final_path, "PNG")

    pattern_type = str(meta.get("pattern_type") or "")
    if pattern_type and pattern_type not in PATTERN_PALETTE:
        raise AnnotationError("纹样类别不合法")
    pattern_color = str(meta.get("pattern_color") or "") or PATTERN_PALETTE.get(
        pattern_type, ""
    )
    return {
        "brick_id": brick_id,
        "point_indices": list(meta.get("point_indices") or []),
        "quad_raw": quad,
        "crop_bbox": bbox,
        "crop_offset": offset,
        "crop_image": str(crop_path.relative_to(root)).replace("\\", "/"),
        "worth_cleaning": worth,
        "worth_cleaning_truth": worth,
        "quad_truth": quad,
        "is_complete_truth": True,
        "final_shape_truth": (
            "square"
            if actual_shape == "square"
            else "long"
            if actual_shape in {"rect_2_1", "rect_1_2", "rect_custom"}
            else "unknown"
        ),
        "final_rect_truth": {
            "width": final.width,
            "height": final.height,
            "aspect": final_ratio,
        },
        "pattern_type": pattern_type,
        "pattern_color": pattern_color,
        "click_count": _coerce_int(meta.get("click_count"), 0),
        "selected_quad": quad,
        "is_complete": True,
        "final_shape": actual_shape,
        "final_aspect": final_ratio,
        "final_width": final.width,
        "final_height": final.height,
        "final_image": str(final_path.relative_to(root)).replace("\\", "/"),
        "worth_crop": worth_rel,
        "review_status": str(meta.get("review_status") or "approved"),
        "notes": str(meta.get("notes") or ""),
    }


def _remove_dataset_brick_assets(root: Path, image_id: str, brick: dict) -> None:
    safe = _safe_id(image_id)
    brick_id = str(brick.get("brick_id") or "")
    candidates = []
    for key in ("crop_image", "final_image", "worth_crop"):
        value = brick.get(key)
        if isinstance(value, str) and value:
            candidates.append(root / value)
    candidates.extend(
        [
            root / "crops" / safe / f"{brick_id}_crop.png",
            root / "worth" / safe / f"{brick_id}_crop.png",
            root / "not_worth" / safe / f"{brick_id}_crop.png",
        ]
    )
    candidates.extend((root / "final" / safe).glob(f"{brick_id}_*.png"))
    for path in candidates:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            continue


def _move_dataset_worth_asset(root: Path, image_id: str, brick: dict) -> None:
    safe = _safe_id(image_id)
    brick_id = str(brick.get("brick_id") or "")
    crop_rel = brick.get("crop_image") or f"crops/{safe}/{brick_id}_crop.png"
    crop_path = root / crop_rel
    if not crop_path.is_file():
        raise AnnotationError("裁切图不存在，无法切换 worth；请重新生成素材")
    worth = _coerce_bool(brick.get("worth_cleaning"), False)
    target_dir = root / ("worth" if worth else "not_worth") / safe
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{brick_id}_crop.png"
    shutil.copyfile(crop_path, target)
    old_value = brick.get("worth_crop")
    if isinstance(old_value, str) and old_value:
        old = root / old_value
        try:
            if old.is_file() and old.resolve() != target.resolve():
                old.unlink()
        except OSError:
            pass
    brick["worth_crop"] = (
        str(target.relative_to(root)).replace("\\", "/") if worth else None
    )
    brick["worth_cleaning"] = worth
    brick["worth_cleaning_truth"] = worth


def add_dataset_brick(image_id: str, payload: dict) -> dict:
    safe = _safe_id(image_id)
    annotation = _read_annotation(safe)
    image_meta = annotation.get("image") or {}
    points = payload.get("points")
    if not isinstance(points, list) or len(points) != 4:
        raise AnnotationError("新增砖必须正好 4 个角点")
    width = image_meta.get("width") or None
    height = image_meta.get("height") or None
    quad = order_quad(validate_points(points, width, height))
    image = _load_original_image(safe)
    brick_id = _next_dataset_brick_id(annotation)
    meta = {
        "worth_cleaning": _coerce_bool(payload.get("worth_cleaning"), False),
        "pattern_type": str(payload.get("pattern_type") or ""),
        "pattern_color": str(payload.get("pattern_color") or ""),
        "click_count": _coerce_int(payload.get("click_count"), 0),
        "final_shape": str(payload.get("final_shape") or "auto"),
        "review_status": "approved",
        "notes": str(payload.get("notes") or ""),
    }
    record = _make_dataset_brick(image, safe, brick_id, quad, meta)
    annotation.setdefault("bricks", []).append(record)
    annotation["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json_atomic(_annotation_path(safe), annotation)
    rebuild_dataset_indexes()
    return {"ok": True, "image_id": safe, "brick": record}


def update_dataset_brick(image_id: str, brick_id: str, payload: dict) -> dict:
    safe = _safe_id(image_id)
    annotation = _read_annotation(safe)
    brick = _find_dataset_brick(annotation, brick_id)
    image_meta = annotation.get("image") or {}
    quad = _brick_quad_for_ui(brick)
    if not quad:
        raise AnnotationError("砖缺少四点，无法修改")
    meta = {
        "worth_cleaning": _coerce_bool(brick.get("worth_cleaning"), False),
        "pattern_type": str(brick.get("pattern_type") or ""),
        "pattern_color": str(brick.get("pattern_color") or ""),
        "click_count": _coerce_int(brick.get("click_count"), 0),
        "final_shape": str(brick.get("final_shape") or "auto"),
        "review_status": str(brick.get("review_status") or "approved"),
        "notes": str(brick.get("notes") or ""),
        "point_indices": list(brick.get("point_indices") or []),
    }
    geometry_changed = False
    if "points" in payload:
        points = payload.get("points")
        if not isinstance(points, list) or len(points) != 4:
            raise AnnotationError("每块砖必须正好 4 个角点")
        quad = order_quad(
            validate_points(points, image_meta.get("width"), image_meta.get("height"))
        )
        geometry_changed = True
    if "final_shape" in payload:
        meta["final_shape"] = str(payload.get("final_shape") or "auto")
        if meta["final_shape"] not in DATASET_FINAL_SHAPES:
            raise AnnotationError("最终形状不合法")
        geometry_changed = True
    for key in ("worth_cleaning", "pattern_type", "pattern_color", "notes"):
        if key in payload:
            meta[key] = payload[key]
    if "pattern_type" in payload and "pattern_color" not in payload:
        meta["pattern_color"] = PATTERN_PALETTE.get(str(meta.get("pattern_type") or ""), "")
    if "click_count" in payload:
        meta["click_count"] = _coerce_int(payload.get("click_count"), 0)

    root = _export_dir()
    if geometry_changed:
        image = _load_original_image(safe)
        _remove_dataset_brick_assets(root, safe, brick)
        record = _make_dataset_brick(image, safe, brick_id, quad, meta)
        bricks = annotation.get("bricks") or []
        for index, item in enumerate(bricks):
            if str(item.get("brick_id") or "") == brick_id:
                bricks[index] = record
                break
    else:
        worth_changed = "worth_cleaning" in payload and _coerce_bool(
            payload.get("worth_cleaning"), False
        ) != _coerce_bool(brick.get("worth_cleaning"), False)
        brick["worth_cleaning"] = _coerce_bool(meta.get("worth_cleaning"), False)
        brick["worth_cleaning_truth"] = brick["worth_cleaning"]
        brick["pattern_type"] = str(meta.get("pattern_type") or "")
        if brick["pattern_type"] and brick["pattern_type"] not in PATTERN_PALETTE:
            raise AnnotationError("纹样类别不合法")
        brick["pattern_color"] = str(meta.get("pattern_color") or "") or PATTERN_PALETTE.get(
            brick["pattern_type"], ""
        )
        brick["click_count"] = _coerce_int(meta.get("click_count"), 0)
        brick["notes"] = str(meta.get("notes") or "")
        if worth_changed:
            _move_dataset_worth_asset(root, safe, brick)
    annotation["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json_atomic(_annotation_path(safe), annotation)
    rebuild_dataset_indexes()
    return {"ok": True, "image_id": safe, "brick_id": brick_id}


def delete_dataset_brick(image_id: str, brick_id: str) -> dict:
    safe = _safe_id(image_id)
    annotation = _read_annotation(safe)
    brick = _find_dataset_brick(annotation, brick_id)
    root = _export_dir()
    _remove_dataset_brick_assets(root, safe, brick)
    annotation["bricks"] = [
        item
        for item in annotation.get("bricks") or []
        if str(item.get("brick_id") or "") != brick_id
    ]
    annotation["rejected_brick_ids"] = [
        item
        for item in annotation.get("rejected_brick_ids") or []
        if str(item) != brick_id
    ]
    annotation["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json_atomic(_annotation_path(safe), annotation)
    rebuild_dataset_indexes()
    return {"ok": True, "image_id": safe, "brick_id": brick_id, "deleted": True}


def update_dataset_image(image_id: str, payload: dict) -> dict:
    safe = _safe_id(image_id)
    annotation = _read_annotation(safe)
    image = annotation.setdefault("image", {})
    if "difficulty" in payload:
        difficulty = str(payload.get("difficulty") or "")
        if difficulty and difficulty not in {"L1", "L2", "L3"}:
            raise AnnotationError("难度只能是 L1/L2/L3")
        image["difficulty"] = difficulty
        image["difficulty_truth"] = difficulty
    if "source_name" in payload:
        source_name = str(payload.get("source_name") or "").strip()
        if source_name:
            image["source_path"] = source_name
    annotation["updated_at"] = datetime.now().isoformat(timespec="seconds")
    _write_json_atomic(_annotation_path(safe), annotation)
    rebuild_dataset_indexes()
    return {"ok": True, "image_id": safe}


def delete_dataset_image(image_id: str, delete_source: bool = False) -> dict:
    safe = _safe_id(image_id)
    _read_annotation(safe)
    root = _export_dir()
    removed: list[str] = []
    annotation_path = _annotation_path(safe)
    annotation_path.unlink(missing_ok=True)
    removed.append(str(annotation_path))
    for sub in ("crops", "worth", "not_worth", "final", "runs"):
        folder = root / sub / safe
        if folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(str(folder))
    if delete_source:
        image_path = _original_image_path(safe)
        if image_path is not None:
            image_path.unlink(missing_ok=True)
            removed.append(str(image_path))
        draft_path = _draft_path(safe)
        if draft_path.is_file():
            draft_path.unlink(missing_ok=True)
            removed.append(str(draft_path))
        run_dir = RUNS_DIR / safe
        if run_dir.is_dir():
            shutil.rmtree(run_dir, ignore_errors=True)
            removed.append(str(run_dir))
    rebuild_dataset_indexes()
    return {
        "ok": True,
        "image_id": safe,
        "deleted_formal": True,
        "delete_source": bool(delete_source),
        "removed": removed,
    }


def dataset_image_content(image_id: str, thumb: bool = False) -> tuple[bytes, str]:
    path = _original_image_path(image_id)
    if path is None:
        raise AnnotationError("原图不存在")
    if not thumb:
        suffix = path.suffix.lower()
        ctype = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".webp": "image/webp",
            ".bmp": "image/bmp",
        }.get(suffix, "application/octet-stream")
        return path.read_bytes(), ctype
    try:
        with Image.open(path) as image:
            image = ImageOps.exif_transpose(image).convert("RGB")
            image.thumbnail((240, 240))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=82)
            return buffer.getvalue(), "image/jpeg"
    except Exception as exc:
        raise AnnotationError(f"缩略图生成失败：{exc}") from exc


def dataset_asset_content(image_id: str, brick_id: str, kind: str) -> tuple[bytes, str]:
    annotation = _read_annotation(image_id)
    brick = _find_dataset_brick(annotation, brick_id)
    safe = _safe_id(image_id)
    root = _export_dir()
    if kind == "crop":
        rel = brick.get("crop_image")
    elif kind == "final":
        rel = brick.get("final_image")
    elif kind == "worth":
        rel = brick.get("worth_crop")
        if not rel:
            rel = f"not_worth/{safe}/{brick_id}_crop.png"
    else:
        raise AnnotationError("未知素材类型")
    if not isinstance(rel, str) or not rel:
        raise AnnotationError("素材不存在")
    path = (root / rel).resolve()
    root_resolved = root.resolve()
    if root_resolved not in path.parents or not path.is_file():
        raise AnnotationError("素材不存在")
    return path.read_bytes(), "image/png"


def _exported_runs(image_id: str) -> list[dict]:
    folder = _export_dir() / "runs" / _safe_id(image_id)
    if not folder.is_dir():
        return []
    runs = []
    for path in sorted(folder.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict):
            runs.append(data)
    return runs


def rebuild_dataset_indexes() -> dict:
    root = _export_dir()
    annotations: list[dict] = []
    annotation_dir = root / "annotations"
    if annotation_dir.is_dir():
        for path in sorted(annotation_dir.glob("*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(data, dict):
                annotations.append(data)

    image_rows: list[dict] = []
    brick_rows: list[dict] = []
    run_rows: list[dict] = []
    matrix_rows: list[dict] = []
    manifest_images: list[dict] = []
    now = datetime.now().isoformat(timespec="seconds")

    for annotation in annotations:
        image = annotation.get("image") or {}
        image_id = _safe_id(str(image.get("image_id") or ""))
        bricks = annotation.get("bricks") or []
        difficulty = image.get("difficulty_truth") or image.get("difficulty") or ""
        exported_at = annotation.get("exported_at") or ""
        runs = _exported_runs(image_id)
        image_rows.append(
            {
                "image_id": image_id,
                "source_name": image.get("source_path") or image_id,
                "width": image.get("width") or 0,
                "height": image.get("height") or 0,
                "difficulty": difficulty,
                "exported_at": exported_at,
                "brick_total": len(bricks),
                "worth_count": sum(1 for item in bricks if item.get("worth_cleaning")),
                "not_worth_count": sum(1 for item in bricks if not item.get("worth_cleaning")),
                "rejected_count": len(annotation.get("rejected_brick_ids") or []),
                "run_count": len(runs),
            }
        )
        for brick in bricks:
            brick_rows.append(
                {
                    "image_id": image_id,
                    "brick_id": brick.get("brick_id", ""),
                    "point_indices": json.dumps(brick.get("point_indices") or [], ensure_ascii=False),
                    "quad_raw": json.dumps(
                        brick.get("quad_truth") or brick.get("quad_raw") or [], ensure_ascii=False
                    ),
                    "crop_bbox": json.dumps(brick.get("crop_bbox") or [], ensure_ascii=False),
                    "worth_cleaning": str(bool(brick.get("worth_cleaning"))).lower(),
                    "pattern_type": brick.get("pattern_type", ""),
                    "pattern_color": brick.get("pattern_color", ""),
                    "click_count": brick.get("click_count", 0),
                    "final_shape": brick.get("final_shape", ""),
                    "final_aspect": brick.get("final_aspect", ""),
                    "crop_image": brick.get("crop_image", ""),
                    "final_image": brick.get("final_image", ""),
                    "review_status": brick.get("review_status", ""),
                    "notes": brick.get("notes", ""),
                }
            )
        truth = {
            "image_id": image_id,
            "difficulty": difficulty,
            "width": image.get("width"),
            "height": image.get("height"),
            "bricks": [_truth_brick(item) for item in bricks],
            "source": "annotation",
        }
        for run in runs:
            run_rows.append(
                {
                    "image_id": image_id,
                    "run_id": run.get("run_id", ""),
                    "run_batch_id": run.get("run_batch_id", ""),
                    "model": run.get("model", ""),
                    "thinking_enabled": run.get("thinking_enabled", ""),
                    "prompt_version": run.get("prompt_version", ""),
                    "seed": run.get("seed", ""),
                    "run_type": run.get("run_type", ""),
                }
            )
            metrics = evaluate_run(truth, run, image.get("width"), image.get("height"))
            matrix_rows.append(_run_matrix_row(image_id, {**run, **metrics}))
        manifest_images.append(
            {
                "image_id": image_id,
                "source_name": image.get("source_path") or image_id,
                "width": image.get("width") or 0,
                "height": image.get("height") or 0,
                "exported_at": exported_at,
                "brick_count": len(bricks),
                "worth_count": sum(1 for item in bricks if item.get("worth_cleaning")),
                "rejected_count": len(annotation.get("rejected_brick_ids") or []),
                "run_count": len(runs),
                "annotation": f"annotations/{image_id}.json",
            }
        )

    _write_csv_replace(
        root / "images.csv",
        [
            "image_id",
            "source_name",
            "width",
            "height",
            "difficulty",
            "exported_at",
            "brick_total",
            "worth_count",
            "not_worth_count",
            "rejected_count",
            "run_count",
        ],
        image_rows,
    )
    _write_csv_replace(
        root / "bricks.csv",
        [
            "image_id",
            "brick_id",
            "point_indices",
            "quad_raw",
            "crop_bbox",
            "worth_cleaning",
            "pattern_type",
            "pattern_color",
            "click_count",
            "final_shape",
            "final_aspect",
            "crop_image",
            "final_image",
            "review_status",
            "notes",
        ],
        brick_rows,
    )
    _write_csv_replace(
        root / "runs.csv",
        ["image_id", "run_id", "run_batch_id", "model", "thinking_enabled", "prompt_version", "seed", "run_type"],
        run_rows,
    )
    _write_csv_replace(root / "run_matrix.csv", RUN_MATRIX_FIELDS, matrix_rows)
    _write_json_atomic(
        root / "manifest.json",
        {"version": "1.0", "updated_at": now, "images": manifest_images},
    )
    return {
        "ok": True,
        "images": len(image_rows),
        "bricks": len(brick_rows),
        "runs": len(run_rows),
        "matrix_rows": len(matrix_rows),
    }


# ---------------------------------------------------------------------------
# HTTP
# ---------------------------------------------------------------------------


class Handler(BaseHTTPRequestHandler):
    server_version = "MultiQuad/1.0"

    def log_message(self, *args):
        pass

    def _send(
        self,
        code: int,
        body,
        ctype: str = "application/json; charset=utf-8",
        extra=None,
    ):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        url = urlparse(self.path)
        query = parse_qs(url.query)
        try:
            if url.path in ("/", "/index.html", "/annotate", "/annotate/", "/annotate/index.html"):
                return self._send(
                    200,
                    (WEB_DIR / "index.html").read_text(encoding="utf-8"),
                    "text/html; charset=utf-8",
                )
            if url.path == "/annotate/static/app.js":
                return self._send(
                    200,
                    (WEB_DIR / "app.js").read_text(encoding="utf-8"),
                    "application/javascript; charset=utf-8",
                )
            if url.path == "/annotate/static/style.css":
                return self._send(
                    200,
                    (WEB_DIR / "style.css").read_text(encoding="utf-8"),
                    "text/css; charset=utf-8",
                )
            if url.path in ("/annotate/dataset", "/annotate/dataset/", "/annotate/dataset.html"):
                return self._send(
                    200,
                    (WEB_DIR / "dataset.html").read_text(encoding="utf-8"),
                    "text/html; charset=utf-8",
                )
            if url.path == "/annotate/static/dataset.js":
                return self._send(
                    200,
                    (WEB_DIR / "dataset.js").read_text(encoding="utf-8"),
                    "application/javascript; charset=utf-8",
                )
            if url.path == "/annotate/api/dataset/images":
                return self._send(
                    200,
                    list_dataset_images(
                        query.get("keyword", [""])[0],
                        query.get("difficulty", [""])[0],
                    ),
                )
            if url.path == "/annotate/api/dataset/image":
                return self._send(
                    200, get_dataset_image(query.get("image_id", [""])[0])
                )
            if url.path == "/annotate/api/dataset/image-file":
                image_id = query.get("image_id", [""])[0]
                thumb = query.get("thumb", ["0"])[0].lower() in {"1", "true", "yes"}
                body, ctype = dataset_image_content(image_id, thumb)
                return self._send(200, body, ctype)
            if url.path == "/annotate/api/dataset/asset":
                body, ctype = dataset_asset_content(
                    query.get("image_id", [""])[0],
                    query.get("brick_id", [""])[0],
                    query.get("kind", ["crop"])[0],
                )
                return self._send(200, body, ctype)
            if url.path == "/annotate/api/image/info":
                # 产品接入补丁：按 image_id 查询已登记原图的基本信息（不经过上传）
                image_id = query.get("image_id", [""])[0]
                with LOCK:
                    item = FILES.get(image_id)
                if not item or not item["path"].is_file():
                    return self._send(404, {"error": "图片不存在"})
                return self._send(
                    200,
                    {
                        "image_id": image_id,
                        "name": item.get("name", image_id),
                        "width": item.get("width"),
                        "height": item.get("height"),
                    },
                )
            if url.path == "/annotate/api/health":
                return self._send(200, {"ok": True, "service": "multi-quad-annotation"})
            if url.path == "/annotate/api/image":
                image_id = query.get("id", [""])[0]
                with LOCK:
                    item = FILES.get(image_id)
                if not item or not item["path"].is_file():
                    return self._send(404, {"error": "图片不存在"})
                return self._send(200, item["path"].read_bytes(), "image/png")
            if url.path == "/annotate/api/preview-file":
                token = query.get("token", [""])[0]
                brick = query.get("brick", [""])[0]
                kind = query.get("kind", ["crop"])[0]
                with LOCK:
                    preview = PREVIEWS.get(token)
                if not preview:
                    return self._send(404, {"error": "预览不存在"})
                suffix = "_crop.png" if kind == "crop" else "_final.png"
                path = preview["dir"] / f"{brick}{suffix}"
                if not path.is_file():
                    return self._send(404, {"error": "预览文件不存在"})
                return self._send(200, path.read_bytes(), "image/png")
            if url.path == "/annotate/api/draft":
                image_id = query.get("image_id", [""])[0]
                return self._send(200, load_draft(image_id))
            if url.path == "/annotate/api/runs":
                image_id = query.get("image_id", [""])[0]
                return self._send(200, list_runs(image_id))
            if url.path == "/annotate/api/runs/matrix":
                image_id = query.get("image_id", [""])[0]
                brick_id = query.get("brick_id", [None])[0]
                return self._send(200, build_run_matrix(image_id, brick_id))
            if url.path == "/annotate/api/runs/compare":
                image_id = query.get("image_id", [""])[0]
                brick_id = query.get("brick_id", [None])[0]
                return self._send(200, compare_runs(image_id, brick_id))
            return self._send(404, {"error": "no route"})
        except AnnotationError as exc:
            return self._send(404, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"error": str(exc)})

    def do_POST(self):
        url = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            return self._send(413, {"error": "文件太大"})
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            return self._send(400, {"error": "JSON 格式错误"})
        try:
            if url.path == "/annotate/api/upload":
                return self._handle_upload(body)
            if url.path == "/annotate/api/preview":
                return self._handle_preview(body)
            if url.path == "/annotate/api/export":
                return self._handle_export(body)
            if url.path == "/annotate/api/draft":
                return self._send(200, save_draft(body.get("image_id", ""), body))
            if url.path == "/annotate/api/runs":
                result = save_run(body)
                return self._send(200, result)
            if url.path == "/annotate/api/dataset/image/update":
                return self._send(
                    200, update_dataset_image(body.get("image_id", ""), body)
                )
            if url.path == "/annotate/api/dataset/image/delete":
                return self._send(
                    200,
                    delete_dataset_image(
                        body.get("image_id", ""),
                        _coerce_bool(body.get("delete_source"), False),
                    ),
                )
            if url.path == "/annotate/api/dataset/brick/create":
                return self._send(
                    200, add_dataset_brick(body.get("image_id", ""), body)
                )
            if url.path == "/annotate/api/dataset/brick/update":
                return self._send(
                    200,
                    update_dataset_brick(
                        body.get("image_id", ""),
                        body.get("brick_id", ""),
                        body,
                    ),
                )
            if url.path == "/annotate/api/dataset/brick/delete":
                return self._send(
                    200,
                    delete_dataset_brick(
                        body.get("image_id", ""), body.get("brick_id", "")
                    ),
                )
            if url.path == "/annotate/api/dataset/reindex":
                return self._send(200, rebuild_dataset_indexes())
            return self._send(404, {"error": "no route"})
        except AnnotationError as exc:
            return self._send(400, {"error": str(exc)})
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            return self._send(500, {"error": str(exc)})

    def _handle_upload(self, body):
        name = _safe_id(body.get("name") or "image.png")
        data = body.get("data") or ""
        if "," in data:
            data = data.split(",", 1)[1]
        try:
            raw = base64.b64decode(data)
        except Exception as exc:
            raise AnnotationError("图片 base64 解析失败") from exc
        if not raw:
            raise AnnotationError("图片内容为空")
        try:
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        except Exception as exc:
            raise AnnotationError(f"图片解码失败：{exc}") from exc
        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        image_id = f"{Path(name).stem}_{uuid.uuid4().hex[:8]}"
        path = UPLOAD_DIR / f"{image_id}.png"
        image.save(path, "PNG")
        with LOCK:
            FILES[image_id] = {
                "path": path,
                "name": name,
                "width": image.width,
                "height": image.height,
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
        return self._send(
            200,
            {
                "ok": True,
                "image_id": image_id,
                "name": name,
                "width": image.width,
                "height": image.height,
            },
        )

    def _load_image(self, image_id: str):
        with LOCK:
            item = FILES.get(image_id)
        if not item or not item["path"].is_file():
            raise AnnotationError("图片不存在，请重新上传")
        return Image.open(item["path"]).convert("RGB"), item

    def _handle_preview(self, body):
        image_id = body.get("image_id", "")
        image, _ = self._load_image(image_id)
        result = create_preview(
            image, image_id, body.get("points", []), body.get("bricks", [])
        )
        result["ok"] = True
        return self._send(200, result)

    def _handle_export(self, body):
        image_id = body.get("image_id", "")
        image, item = self._load_image(image_id)
        result = export_dataset(
            image,
            image_id,
            item.get("name", image_id),
            body.get("points", []),
            body.get("bricks", []),
            difficulty=body.get("difficulty"),
            source_sha256=item.get("sha256"),
        )
        return self._send(200, result)


def main():
    for folder in (UPLOAD_DIR, PREVIEW_DIR, DRAFT_DIR, RUNS_DIR, EXPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)
    port = PORT
    if len(os.sys.argv) > 1:
        try:
            port = int(os.sys.argv[1])
        except ValueError:
            pass
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"多砖标注工作台: {url}")
    with contextlib.suppress(Exception):
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()
