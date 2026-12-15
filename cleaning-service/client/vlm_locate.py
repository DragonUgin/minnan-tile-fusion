#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Stage-1 VLM locator adapter (OpenAI-compatible vision endpoint).

The cleaning layer does not embed a VLM.  This adapter lets the mother agent's
vision model read the ruler image produced by `/v1/prepare` and return the four
brick-face corners in original pixels; then the normal clean pipeline runs.

Environment:
  HZ_VLM_BASE     e.g. https://api.openai.com/v1   (OpenAI-compatible)
  HZ_VLM_API_KEY  bearer token
  HZ_VLM_MODEL    e.g. gpt-4o / qwen-vl-max
  HZ_BASE         cleaning service, default http://127.0.0.1:8765

Usage:
  python client/vlm_locate.py --image photo.jpg --mode A [--out result.json]
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import re
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from hz_client import HzClient, HzError  # noqa: E402

PROMPT_V4 = """这是一张花砖墙照片。请找一块“四条边都完整在画面内”的花砖，给出整块砖面四角（含边框，到砖缝）。
忽略贴边/被裁掉的砖；多块完整砖时选面积最大、最靠近画面中心的一块。
如果是长条砖，长边可能一直延伸到画面边缘，不要把长条截成一半。
用 0-1 相对坐标（左上0,0；右下1,1），顺序左上、右上、右下、左下。
只输出 JSON：{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],"complete":true,"confidence":0..1,"note":"..."}"""

PROMPT_BORDER = """这是一张花砖墙照片。请找一块完整的花砖，给出整块砖面四角。
整块砖包括四周的边框、角花、三角形边饰，一直到砖缝；不要只框中央的主花或灰色方块。
如果砖几乎占满画面，四角应接近画面四边（只留砖缝），这是正常的，不是框太大。
忽略贴边/被裁掉的砖；多块完整砖时选面积最大、最靠近画面中心的一块。
用 0-1 相对坐标（左上0,0；右下1,1），顺序左上、右上、右下、左下。
只输出 JSON：{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],"complete":true,"confidence":0..1,"note":"..."}"""

PROMPT_LONG = """这是一张花砖墙照片。请找一块完整的花砖，给出整块砖面四角。
如果是长条砖，长边可能贯穿整个画面，必须框到两端的砖缝，不要只框一半、上半或下半。
整块砖包括边框，直到砖缝；忽略贴边/被裁掉的砖。
用 0-1 相对坐标（左上0,0；右下1,1），顺序左上、右上、右下、左下。
只输出 JSON：{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],"complete":true,"confidence":0..1,"note":"..."}"""

PROMPT = """你是花砖清洗层的定位 VLM。图是一张带像素刻度尺的原图（刻度就是原图像素坐标）。
任务：找出一块“被完整拍到的花砖”的整块砖面四角。

“一块砖”的边界：
- 整块釉面，包括四周的边框、角花、边饰，直到砖缝为止；
- 不要只框中央的主花/主图案；
- 如果砖几乎占满画面，四角应接近画面四边（只留砖缝），这是正常的，不是框太大；
- 不是砖缝中心，不是印花线，不是外框/画框。

要求：
1. 只输出 JSON，不要解释；
2. 格式 {"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]], "complete": true/false, "confidence": 0..1, "note":"..."}
3. 顺序：左上、右上、右下、左下；坐标是原图像素；
4. 如果砖被画幅裁掉，complete=false，仍给出可见范围的四个角；
5. 如果画面里有多块砖，选最完整、最靠近中心的一块。"""

PROMPT_GRID = """你是花砖清洗层的定位 VLM。图是一张带 2% 归一化网格的原图（线间隔 0.02，标签 0.1）。
任务：找出一块“被完整拍到的花砖”的整块砖面四角。

“一块砖”的边界：
- 整块釉面，包括四周的边框、角花、边饰，直到砖缝为止；
- 不要只框中央的主花/主图案；
- 如果砖几乎占满画面，四角应接近画面四边（只留砖缝），这是正常的，不是框太大；
- 不是砖缝中心，不是印花线，不是外框/画框。

坐标用 0–1 相对坐标：左上 (0,0)，右下 (1,1)。
顺序：左上、右上、右下、左下。
只输出 JSON：
{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]], "complete": true/false,
 "confidence": 0..1, "note":"..."}"""


PROMPT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "prompts", "locate")


def _load_prompt(name: str, default: str) -> str:
    """Read prompts/locate/<name>; keep the in-code constant as fallback."""
    try:
        with open(os.path.join(PROMPT_DIR, name), encoding="utf-8-sig") as fh:
            text = fh.read().strip()
        return text + "\n" if text else default
    except OSError:
        return default


PROMPT_V4 = _load_prompt("v4_normal.txt", PROMPT_V4)
PROMPT_BORDER = _load_prompt("v4_border.txt", PROMPT_BORDER)
PROMPT_LONG = _load_prompt("v4_long.txt", PROMPT_LONG)
PROMPT_EDGES = _load_prompt("v4_edges.txt", PROMPT_V4)
PROMPT = _load_prompt("v1_ruler_pixels.txt", PROMPT)
PROMPT_GRID = _load_prompt("v3_grid.txt", PROMPT_GRID)


def call_vlm(img_bytes: bytes, base: str, key: str, model: str, mime: str = "image/jpeg",
             prompt: str = PROMPT) -> str:
    b64 = base64.b64encode(img_bytes).decode()
    payload = {
        "model": model, "temperature": 0, "max_tokens": 1200,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
        ]}],
    }
    # DeepSeek flash 默认深度思考会把正文 token 吃光；none 关掉，保留正文。
    if os.environ.get("HZ_VLM_REASONING_OFF", "1") == "1":
        payload["reasoning_effort"] = "none"
    req = urllib.request.Request(
        base.rstrip("/") + "/chat/completions",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        data = json.loads(resp.read().decode())
    return data["choices"][0]["message"]["content"]


def parse_quad(text: str):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON in VLM reply")
    obj = json.loads(m.group(0))
    q = obj["quad"]
    if len(q) != 4:
        raise ValueError("quad must have 4 points")
    pts = [(float(p[0]), float(p[1])) for p in q]
    top = sorted(pts, key=lambda p: p[1])[:2]
    bottom = sorted(pts, key=lambda p: p[1])[2:]
    top = sorted(top, key=lambda p: p[0])
    bottom = sorted(bottom, key=lambda p: p[0])
    return [top[0], top[1], bottom[1], bottom[0]], obj


def _score_quad(client: HzClient, image: str, quad, radius: int = 30) -> dict:
    """Snap one quad and score it by geometry evidence (no truth)."""
    rr = client.rectify(image, quad, mode="auto", refine=1, refine_radius=radius)
    review = rr.get("review") or {}
    es = float(review.get("edge_support_mean") or 0.0)
    res = float(review.get("border_residue_mean") or 1.0)
    miss = len(review.get("missing_sides") or [])
    score = es - 1.2 * res - 0.12 * miss
    q = quad
    w = ((q[0][0] - q[1][0]) ** 2 + (q[0][1] - q[1][1]) ** 2) ** 0.5
    h = ((q[1][0] - q[2][0]) ** 2 + (q[1][1] - q[2][1]) ** 2) ** 0.5
    aspect = w / max(h, 1e-6)
    # 方砖缺边：可能是吸附半径太小，试一次 400px；长条不试（会把长边吸飞）。
    if miss and 0.75 <= aspect <= 1.33:
        try:
            rr4 = client.rectify(image, quad, mode="auto", refine=1, refine_radius=400)
            rv4 = rr4.get("review") or {}
            es4 = float(rv4.get("edge_support_mean") or 0.0)
            if rv4.get("framing_complete") and es4 > es + 0.05:
                rr, review, es = rr4, rv4, es4
                res = float(rv4.get("border_residue_mean") or 1.0)
                miss = 0
                score = es - 1.2 * res
        except Exception:  # noqa: BLE001
            pass
    is_long = aspect < 0.75 or aspect > 1.33
    key = -res if is_long else score
    return {"snapped_quad": rr.get("quad"), "select_score": round(score, 4),
            "select_key": round(key, 4), "aspect": round(aspect, 3),
            "edge_support": round(es, 4), "residue": round(res, 4),
            "missing_sides": miss}


def _select_best(client: HzClient, image: str, cands: list) -> dict:
    best = None
    for c in cands:
        try:
            rec = dict(c)
            rec.update(_score_quad(client, image, c["quad"]))
        except Exception:  # noqa: BLE001
            continue
        if best is None or rec["select_key"] > best["select_key"]:
            best = rec
    return best or cands[0]


def _zoom_pass(client: HzClient, image: str, coarse, base: str, key: str, model: str) -> dict:
    """Crop around the coarse quad and ask again; map local 0-1 back to the original."""
    from PIL import Image

    im = Image.open(image).convert("RGB")
    W, H = im.size
    xs = [p[0] for p in coarse]
    ys = [p[1] for p in coarse]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    mx, my = 0.30 * (x1 - x0), 0.30 * (y1 - y0)
    cx0, cy0 = max(0, int(x0 - mx)), max(0, int(y0 - my))
    cx1, cy1 = min(W, int(x1 + mx)), min(H, int(y1 + my))
    if cx1 - cx0 < 80 or cy1 - cy0 < 80:
        raise ValueError("zoom crop too small")
    crop = im.crop((cx0, cy0, cx1, cy1))
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=92)
    text = call_vlm(buf.getvalue(), base, key, model, prompt=PROMPT_BORDER + "\n这是粗框附近的局部放大图，坐标相对这张裁剪图。")
    q, obj = parse_quad(text)
    cw, ch = crop.size
    mapped = [[cx0 + x * cw, cy0 + y * ch] for x, y in q]
    rec = _score_quad(client, image, mapped)
    rec.update({"zoom": True, "zoom_box": [cx0, cy0, cx1, cy1],
                "note": obj.get("note", "")})
    return rec


def locate(image: str, client: HzClient | None = None, base: str | None = None,
           key: str | None = None, model: str | None = None, samples: int = 0) -> dict:
    client = client or HzClient()
    base = base or os.environ.get("HZ_VLM_BASE", "")
    key = key or os.environ.get("HZ_VLM_API_KEY", "")
    model = model or os.environ.get("HZ_VLM_MODEL", "")
    if not (base and key and model):
        raise RuntimeError("set HZ_VLM_BASE / HZ_VLM_API_KEY / HZ_VLM_MODEL")
    samples = samples or int(os.environ.get("HZ_VLM_SAMPLES", "4"))
    prep = client.prepare(image)
    mode = os.environ.get("HZ_VLM_INPUT", "original")
    use_grid = mode == "grid_fine" and bool(prep.get("grid_fine_url"))
    if use_grid:
        img_url = prep["grid_fine_url"]
    else:
        img_url = prep["image_url"]
    prompts = [PROMPT_V4, PROMPT_BORDER, PROMPT_LONG, PROMPT_EDGES]
    with urllib.request.urlopen(client.url(img_url), timeout=60) as resp:
        guide = resp.read()

    cands = []
    last_err = None
    for i in range(max(1, samples)):
        prompt = PROMPT_GRID if use_grid else prompts[i % len(prompts)]
        for _attempt in range(2):
            try:
                text = call_vlm(guide, base, key, model, prompt=prompt)
                quad, obj = parse_quad(text)
                normalized = all(0.0 <= v <= 1.5 for p in quad for v in p)
                if normalized:
                    W, H = int(prep["width"]), int(prep["height"])
                    quad = [[max(0.0, min(1.0, x)) * W, max(0.0, min(1.0, y)) * H] for x, y in quad]
                    coord_space = "normalized_0_1"
                else:
                    coord_space = "pixels"
                cands.append({"quad": quad, "coord_space": coord_space,
                              "complete": obj.get("complete"),
                              "confidence": obj.get("confidence"),
                              "note": obj.get("note", ""), "reply": text})
                break
            except Exception as e:  # noqa: BLE001
                last_err = e
    if not cands:
        raise RuntimeError(f"all VLM samples failed: {last_err}")

    if len(cands) == 1:
        best = dict(cands[0])
        try:
            best.update(_score_quad(client, image, best["quad"]))
        except Exception:  # noqa: BLE001  退化四边形/吸附失败时保留粗框
            best.update({"snapped_quad": best["quad"], "select_score": 0.0,
                         "select_key": 0.0})
    else:
        best = _select_best(client, image, cands)
    best = dict(best)
    best["candidates"] = [{k: c[k] for k in ("quad", "complete", "confidence", "note")} for c in cands]
    best["prepare"] = prep

    # 可选第二段：几何没过线（方砖残留高）时，裁粗框周边再读一次。
    if (os.environ.get("HZ_VLM_ZOOM", "0") == "1"
            and 0.75 <= float(best.get("aspect") or 1.0) <= 1.33
            and float(best.get("residue") or 1.0) > 0.03):
        try:
            z = _zoom_pass(client, image, best.get("snapped_quad") or best["quad"], base, key, model)
            best["zoom_result"] = z
            if z["select_key"] > best["select_key"]:
                z["candidates"] = best["candidates"]
                z["prepare"] = prep
                best = z
        except Exception as e:  # noqa: BLE001
            best["zoom_error"] = str(e)[:160]
    return best


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--mode", default="A")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    try:
        loc = locate(a.image)
    except RuntimeError as e:
        print(f"[vlm_locate] {e}", file=sys.stderr)
        print("[vlm_locate] 这是阶段 1 的 VLM 适配器；没有配置视觉端点时不会假装自动。",
              file=sys.stderr)
        sys.exit(2)
    client = HzClient()
    try:
        r = client.clean(a.image, quad=loc["quad"], mode=a.mode, tier="full")
    except HzError as e:
        print(f"[vlm_locate] clean failed: {e}", file=sys.stderr)
        sys.exit(1)
    out = {"quad_source": "vlm", "vlm": {k: loc[k] for k in ("quad", "coord_space", "complete", "confidence", "note")},
           "clean": {k: r.get(k) for k in ("status", "width", "height", "framing_complete",
                                           "missing_sides", "review", "notes", "job")}}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    print(text)
    if a.out:
        with open(a.out, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
