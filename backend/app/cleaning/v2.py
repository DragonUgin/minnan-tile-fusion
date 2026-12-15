"""清洗层 v2：五步链（locate_raw → snap_edges → warp → qc → trace）。

与 ``pipeline.clean_upload`` 的分工：
- ``pipeline`` 保留为 legacy 单链入口；
- ``v2`` 只做一次吸附，禁止“先透视再吸附”和二次吸附。
"""

from __future__ import annotations

import hashlib
import io
import uuid
from collections.abc import Callable, Sequence
from typing import Any

from PIL import Image

from .pipeline import (
    CleanUpload,
    _edges_png,
    _operation_record,
    _preview_png,
    _source_size,
    _summary,
    validate_normalized_quad,
)
from .quad import CleaningError, clean_tile_normalized


def _normalized_from_pixels(
    quad_pixels: Sequence[Sequence[float]], width: int, height: int
) -> list[list[float]]:
    return [
        [
            min(max(float(point[0]) / max(width, 1), 0.0), 1.0),
            min(max(float(point[1]) / max(height, 1), 0.0), 1.0),
        ]
        for point in quad_pixels
    ]


def clean_upload_v2(
    image_bytes: bytes,
    quad_norm: Sequence[Sequence[float]] | None = None,
    *,
    size: int = 1024,
    mode: str = "auto",
    refine_radius: float = 10.0,
    want_preview: bool = True,
    want_edges: bool = True,
    clean_mode: str = "manual",
    locate_config: Any = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> CleanUpload:
    """五步清洗：VLM 原始四点 → 逐边吸附一次 → 透视 → QC → 记录。

    ``on_event`` 在每个真实阶段完成时收到一条事件（坐标统一归一化到 0..1），
    供任务层落库、前端逐步回放；不传则行为与之前完全一致。
    """
    import time

    started = time.perf_counter()

    def emit(stage: str, payload: dict[str, Any]) -> None:
        if on_event is None:
            return
        event = {"stage": stage, "t_ms": round((time.perf_counter() - started) * 1000, 1)}
        event.update(payload)
        try:
            on_event(event)
        except Exception:  # noqa: BLE001, S110
            pass  # 进度发布失败不能影响清洗主链

    def norm(quad: Any, width: int, height: int) -> list[list[float]] | None:
        if not quad:
            return None
        return [
            [
                round(min(max(float(point[0]) / max(width, 1), 0.0), 1.0), 6),
                round(min(max(float(point[1]) / max(height, 1), 0.0), 1.0), 6),
            ]
            for point in quad
        ]

    if not image_bytes:
        raise CleaningError("图像内容为空")
    if clean_mode not in {"manual", "auto"}:
        raise CleaningError("clean_mode 只支持 manual 或 auto")

    locate_info: dict[str, Any] | None = None
    width, height = _source_size(image_bytes)
    if clean_mode == "auto":
        from .locate import locate_quad

        def on_sample(sample: dict[str, Any]) -> None:
            emit(
                "vlm_sample",
                {
                    "index": sample["index"],
                    "total": sample["total"],
                    "prompt": sample["prompt"],
                    "quad": norm(sample["quad"], width, height),
                    "complete": sample["complete"],
                    "confidence": sample["confidence"],
                    "note": sample["note"],
                },
            )

        located = locate_quad(image_bytes, config=locate_config, on_sample=on_sample)
        quad_pixels = located.get("quad")
        if not quad_pixels:
            raise CleaningError("自动定位未返回原始四角")
        quad = _normalized_from_pixels(quad_pixels, width, height)
        locate_info = {
            "quad_raw": quad_pixels,
            "select_score": located.get("select_score"),
            "select_key": located.get("select_key"),
            "aspect": located.get("aspect"),
            "model": located.get("model"),
        }
        method = "v2_locate_raw+snap_edges+warp"
        emit(
            "vlm_selected",
            {
                "model": located.get("model"),
                "quad_raw": norm(quad_pixels, width, height),
                "quad_presnapped": norm(located.get("snapped_quad"), width, height),
                "select_score": located.get("select_score"),
                "aspect": located.get("aspect"),
                "edge_support": located.get("edge_support"),
                "residue": located.get("residue"),
                "missing_sides": located.get("missing_sides"),
                "candidate_count": len(located.get("candidates") or []),
            },
        )
    else:
        if quad_norm is None:
            raise CleaningError("manual 模式需要提供四角")
        quad = validate_normalized_quad(quad_norm)
        method = "v2_manual_quad+snap_edges+warp"
        emit("manual_quad", {"quad_raw": [list(point) for point in quad]})

    result = clean_tile_normalized(
        image_bytes,
        quad,
        size=size,
        mode=mode,
        refine=True,
        refine_radius=refine_radius,
    )
    refine_info = result.refine or {}
    edges_raw = refine_info.get("edges") or []
    edges = []
    for index, edge in enumerate(edges_raw):
        line = edge.get("line") if isinstance(edge, dict) else None
        edges.append(
            {
                "index": index,
                "line": norm(line, width, height) if line else None,
                "offset": edge.get("offset") if isinstance(edge, dict) else None,
                "angle_deg": edge.get("angle_deg") if isinstance(edge, dict) else None,
                "score": edge.get("score") if isinstance(edge, dict) else None,
                "length": edge.get("length") if isinstance(edge, dict) else None,
            }
        )
    emit(
        "snap",
        {
            "quad_source": norm(refine_info.get("coarse"), width, height) or [list(p) for p in quad],
            "quad_snapped": norm(refine_info.get("refined"), width, height),
            "edges": edges,
        },
    )
    shape = "square" if abs(float(result.aspect) - 1.0) < 0.08 else "long"
    emit(
        "warp",
        {
            "quad_final": norm(result.quad, width, height),
            "output_size": {"width": result.width, "height": result.height},
            "aspect": result.aspect,
            "shape": shape,
            "inset_px": result.inset,
        },
    )
    emit(
        "qc",
        {
            "border_residue": result.border_residue_mean,
            "edge_support": result.edge_support_mean,
            "framing_complete": result.framing_complete,
            "missing_sides": list(result.missing_sides),
            "needs_review": result.needs_review,
            "notes": list(result.notes),
        },
    )
    trace = {
        "schema_version": "clean.trace.v1",
        "run_id": uuid.uuid4().hex,
        "image_sha256": hashlib.sha256(image_bytes).hexdigest(),
        "run_type": "product_trace",
        "model": (locate_info or {}).get("model"),
        "thinking_enabled": None,
        "prompt_version": None,
        "seed": None,
        "stages": {
            "vlm_locate": {
                "quad_raw_pred": (locate_info or {}).get("quad_raw"),
                "confidence": (locate_info or {}).get("select_score"),
            }
            if locate_info
            else None,
            "cv_snap": {
                "source_quad": quad,
                "quad_snapped_pred": (result.refine or {}).get("refined"),
            },
            "warp": {
                "quad_final_pred": result.quad,
                "final_shape_pred": shape,
                "final_rect_pred": {
                    "width": result.width,
                    "height": result.height,
                    "aspect": result.aspect,
                },
            },
            "qc": {
                "border_residue": result.border_residue_mean,
                "edge_support": result.edge_support_mean,
                "needs_review": result.needs_review,
            },
        },
        "timings_ms": {},
    }
    buffer = io.BytesIO()
    Image.fromarray(result.rgb).save(buffer, format="PNG")
    return CleanUpload(
        png=buffer.getvalue(),
        operation=_operation_record(result, quad, width, height),
        summary=_summary(result, width, height, method=method, locate=locate_info),
        preview_png=_preview_png(image_bytes, result) if want_preview else None,
        edges_png=_edges_png(image_bytes, result) if want_edges else None,
        attempts=list(result.attempts),
        refine=result.refine,
        locate=locate_info,
        trace=trace,
        method=method,
    )


def compare_cleaning(
    image_bytes: bytes,
    quad_norm: Sequence[Sequence[float]] | None = None,
    *,
    clean_mode: str = "manual",
) -> dict[str, Any]:
    """legacy vs v2 双跑摘要；用于人工核对，不改变主链。"""
    from .pipeline import clean_upload

    legacy = clean_upload(
        image_bytes,
        quad_norm,
        clean_mode=clean_mode,
        refine=True,
        want_preview=False,
        want_edges=False,
    )
    v2 = clean_upload_v2(
        image_bytes,
        quad_norm,
        clean_mode=clean_mode,
        want_preview=False,
        want_edges=False,
    )
    return {
        "legacy": legacy.summary,
        "v2": v2.summary,
        "same_png": legacy.png == v2.png,
    }