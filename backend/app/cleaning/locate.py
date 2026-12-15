"""VLM 定位适配器：OpenAI 兼容视觉端点 + 本地几何选优。

移植自清洗层 v1.1 的 ``client/vlm_locate.py``，区别是不再通过 HTTP 调用
清洗层 ``/v1/prepare`` / ``/v1/rectify``，而是用本地 ``stages`` / ``refine`` /
``quad`` 完成候选构造与几何评分。
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx
import numpy as np
from PIL import Image

from .quad import CleaningError, clean_tile
from .refine import gradient_maps, snap_quad_grad
from .stages import prepare

__all__ = [
    "CleaningNeedsVlm",
    "VlmConfig",
    "locate_quad",
]


class CleaningNeedsVlm(CleaningError):
    """未配置 VLM，或 VLM 返回无法形成有效四角。"""


@dataclass(frozen=True)
class VlmConfig:
    base: str
    api_key: str
    model: str
    timeout_ms: int = 30_000
    max_retries: int = 1
    samples: int = 4
    input_mode: str = "original"
    reasoning_off: bool = True

    @classmethod
    def from_env(cls) -> VlmConfig:
        saved: dict[str, Any] = {}
        try:
            from app.core.config import get_settings
            from app.services.cleaning_config import load_provider

            saved = load_provider(get_settings())
        except Exception:  # noqa: BLE001
            saved = {}
        use_saved = bool(saved.get("base_url") and saved.get("api_key") and saved.get("model"))
        return cls(
            base=(saved.get("base_url") if use_saved else None)
            or os.environ.get("APP_CLEAN_VLM_BASE")
            or os.environ.get("HZ_VLM_BASE", ""),
            api_key=(saved.get("api_key") if use_saved else None)
            or os.environ.get("APP_CLEAN_VLM_API_KEY")
            or os.environ.get("HZ_VLM_API_KEY", ""),
            model=(saved.get("model") if use_saved else None)
            or os.environ.get("APP_CLEAN_VLM_MODEL")
            or os.environ.get("HZ_VLM_MODEL", ""),
            timeout_ms=int(
                os.environ.get("APP_CLEAN_VLM_TIMEOUT_MS")
                or os.environ.get("HZ_VLM_TIMEOUT_MS")
                or "30000"
            ),
            max_retries=int(
                os.environ.get("APP_CLEAN_VLM_MAX_RETRIES")
                or os.environ.get("HZ_VLM_MAX_RETRIES")
                or "1"
            ),
            samples=int(
                os.environ.get("APP_CLEAN_VLM_SAMPLES")
                or os.environ.get("HZ_VLM_SAMPLES")
                or "4"
            ),
            input_mode=os.environ.get("APP_CLEAN_VLM_INPUT")
            or os.environ.get("HZ_VLM_INPUT", "original"),
            reasoning_off=not bool(saved.get("thinking_enabled")) if use_saved else True,
        )

    def available(self) -> bool:
        return bool(self.base and self.api_key and self.model)


_PROMPT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts", "locate")

_DEFAULT_PROMPT = """你是花砖清洗层的定位 VLM。图是一张花砖照片。
任务：找出一块“被完整拍到的花砖”的整块砖面四角。
整块砖包括四周的边框、角花、边饰，直到砖缝为止；不要只框中央的主花。
如果砖几乎占满画面，四角应接近画面四边；忽略贴边/被裁掉的砖。
只输出 JSON：{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],"complete":true,"confidence":0..1,"note":"..."}
顺序：左上、右上、右下、左下。坐标可以是 0-1 相对坐标。"""


def _load_prompt(name: str, default: str) -> str:
    path = os.path.join(_PROMPT_DIR, name)
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read().strip()
        return text + "\n" if text else default
    except OSError:
        return default


PROMPT_V4 = _load_prompt("v4_normal.txt", _DEFAULT_PROMPT)
PROMPT_BORDER = _load_prompt("v4_border.txt", _DEFAULT_PROMPT)
PROMPT_LONG = _load_prompt("v4_long.txt", _DEFAULT_PROMPT)
PROMPT_EDGES = _load_prompt("v4_edges.txt", _DEFAULT_PROMPT)
PROMPT_GRID = _load_prompt("v3_grid.txt", _DEFAULT_PROMPT)
PROMPT_NAMES = {
    id(PROMPT_V4): "标准",
    id(PROMPT_BORDER): "边框",
    id(PROMPT_LONG): "长条",
    id(PROMPT_EDGES): "四边",
    id(PROMPT_GRID): "网格",
}


def _parse_quad(text: str) -> tuple[list[list[float]], dict[str, Any]]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        raise ValueError("no JSON in VLM reply")
    obj = json.loads(match.group(0))
    quad = obj.get("quad")
    if not isinstance(quad, list) or len(quad) != 4:
        raise ValueError("quad must have 4 points")
    points = [(float(point[0]), float(point[1])) for point in quad]
    top = sorted(points, key=lambda point: point[1])[:2]
    bottom = sorted(points, key=lambda point: point[1])[2:]
    top = sorted(top, key=lambda point: point[0])
    bottom = sorted(bottom, key=lambda point: point[0])
    return [list(top[0]), list(top[1]), list(bottom[1]), list(bottom[0])], obj


def _call_vlm(guide: bytes, config: VlmConfig, prompt: str) -> str:
    mime = "image/png" if guide[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
    encoded = base64.b64encode(guide).decode()
    payload: dict[str, Any] = {
        "model": config.model,
        "temperature": 0,
        "max_tokens": 1200,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{encoded}"},
                    },
                ],
            }
        ],
    }
    if config.reasoning_off:
        payload["reasoning_effort"] = "none"
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {config.api_key}"}
    last_error: Exception | None = None
    for _ in range(max(1, config.max_retries + 1)):
        try:
            with httpx.Client(timeout=config.timeout_ms / 1000.0, trust_env=False) as client:
                response = client.post(
                    config.base.rstrip("/") + "/chat/completions",
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()
                data = response.json()
            return data["choices"][0]["message"]["content"]
        except Exception as exc:  # noqa: BLE001
            last_error = exc
    raise CleaningNeedsVlm(f"needs_vlm: VLM 调用失败: {last_error}") from last_error


def _image_geometry(image_bytes: bytes) -> tuple[int, int]:
    with Image.open(io.BytesIO(image_bytes)) as image:
        return image.width, image.height


def _score_quad(image_bytes: bytes, quad: list[list[float]]) -> dict[str, Any]:
    """用本地砖缝吸附 + QC 给候选打分（不依赖清洗层 HTTP）。"""
    width, height = _image_geometry(image_bytes)
    with Image.open(io.BytesIO(image_bytes)) as image:
        gray = np.asarray(image.convert("L"), dtype=np.float32) / 255.0
    gx, gy = gradient_maps(gray)
    snapped = snap_quad_grad(gx, gy, quad, radius=30, angle_deg=0.8, stations=120)
    candidate = snapped.get("quad") or quad
    result = clean_tile(image_bytes, candidate, size=1024, mode="auto", refine=False)
    edge_support = float(result.edge_support_mean)
    residue = float(result.border_residue_mean)
    missing = len(result.missing_sides)
    score = edge_support - 1.2 * residue - 0.12 * missing
    q = np.asarray(candidate, dtype=np.float64)
    top = float(np.linalg.norm(q[1] - q[0]))
    side = float(np.linalg.norm(q[2] - q[1]))
    aspect = top / max(side, 1e-6)
    is_long = aspect < 0.75 or aspect > 1.33
    return {
        "snapped_quad": [[round(float(x), 2), round(float(y), 2)] for x, y in q],
        "select_score": round(float(score), 4),
        "select_key": round(float(-residue if is_long else score), 4),
        "aspect": round(aspect, 3),
        "edge_support": round(edge_support, 4),
        "residue": round(residue, 4),
        "missing_sides": missing,
        "width": width,
        "height": height,
    }


def locate_quad(
    image_bytes: bytes,
    *,
    config: VlmConfig | None = None,
    samples: int | None = None,
    on_sample: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """调用 VLM 取四角，并用本地几何评分选出最佳候选。

    ``on_sample`` 在每次 VLM 采样解析成功后被调用（用于向前端发布真实进度）。
    """
    config = config or VlmConfig.from_env()
    if not config.available():
        raise CleaningNeedsVlm(
            "needs_vlm: 未配置 APP_CLEAN_VLM_BASE / APP_CLEAN_VLM_API_KEY / APP_CLEAN_VLM_MODEL"
        )
    width, height = _image_geometry(image_bytes)
    if config.input_mode == "grid_fine":
        guide = prepare(image_bytes).grid_fine_png
        prompts = [PROMPT_GRID]
    else:
        guide = image_bytes
        prompts = [PROMPT_V4, PROMPT_BORDER, PROMPT_LONG, PROMPT_EDGES]

    count = samples if samples is not None else config.samples
    candidates: list[dict[str, Any]] = []
    last_error: Exception | None = None
    for index in range(max(1, count)):
        prompt = prompts[index % len(prompts)]
        try:
            text = _call_vlm(guide, config, prompt)
            quad, obj = _parse_quad(text)
            normalized = all(0.0 <= value <= 1.5 for point in quad for value in point)
            if normalized:
                quad = [
                    [max(0.0, min(1.0, x)) * width, max(0.0, min(1.0, y)) * height]
                    for x, y in quad
                ]
            candidates.append(
                {
                    "quad": quad,
                    "complete": obj.get("complete"),
                    "confidence": obj.get("confidence"),
                    "note": obj.get("note", ""),
                    "reply": text,
                }
            )
            if on_sample is not None:
                try:
                    on_sample(
                        {
                            "index": index,
                            "total": max(1, count),
                            "prompt": PROMPT_NAMES.get(id(prompt), prompt),
                            "quad": [[round(float(x), 2), round(float(y), 2)] for x, y in quad],
                            "complete": obj.get("complete"),
                            "confidence": obj.get("confidence"),
                            "note": obj.get("note", ""),
                        }
                    )
                except Exception:  # noqa: BLE001, S110
                    pass  # 进度回调失败不影响定位
        except Exception as exc:  # noqa: BLE001
            last_error = exc

    if not candidates:
        raise CleaningNeedsVlm(f"needs_vlm: 所有 VLM 采样均失败: {last_error}")

    best: dict[str, Any] | None = None
    for candidate in candidates:
        try:
            scored = dict(candidate)
            scored.update(_score_quad(image_bytes, candidate["quad"]))
        except Exception:  # noqa: BLE001, S112
            continue
        if best is None or float(scored["select_key"]) > float(best["select_key"]):
            best = scored
    if best is None:
        best = dict(candidates[0])
        best.update(
            {
                "snapped_quad": candidates[0]["quad"],
                "select_score": 0.0,
                "select_key": 0.0,
                "aspect": 1.0,
                "edge_support": 0.0,
                "residue": 1.0,
                "missing_sides": 0,
                "width": width,
                "height": height,
            }
        )
    best["candidates"] = [
        {
            "quad": item["quad"],
            "complete": item["complete"],
            "confidence": item["confidence"],
            "note": item["note"],
        }
        for item in candidates
    ]
    best["method"] = "vlm_locate+cv_snap"
    best["model"] = config.model
    return best