#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""VLM preselect: ask for a window that contains one complete tile (margins allowed).

The service does not embed a VLM; this is the client-side adapter, same pattern as
vlm_locate.py. Truth is NOT used here.

Usage:
  python client/vlm_preselect.py --image 836.jpg --outdir out/preselect_836
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import vlm_locate  # noqa: E402
from hz_client import HzClient  # noqa: E402

PROMPT_FILE = os.path.join(ROOT, "prompts", "locate", "v4_window.txt")
FALLBACK = """这是一张花砖近景照片。请选一个“预选窗口”：
窗口里至少完整包含一块砖；四周可以带一点邻砖/砖缝，但不要框进第二块完整砖。
用 0-1 相对坐标给四角，顺序左上、右上、右下、左下。
只输出 JSON：{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],"note":"..."}"""


def load_prompt() -> str:
    try:
        with open(PROMPT_FILE, encoding="utf-8-sig") as fh:
            return fh.read().strip()
    except OSError:
        return FALLBACK


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--outdir", default="")
    ap.add_argument("--crop", action="store_true", help="also save an axis-aligned window crop")
    ap.add_argument("--margin", type=float, default=0.05,
                    help="expand the returned window by this fraction (default 5%%)")
    ap.add_argument("--samples", type=int, default=1,
                    help="ask the VLM N times and pick by area/aspect (truth-free)")
    a = ap.parse_args()

    base = os.environ.get("HZ_VLM_BASE", "")
    key = os.environ.get("HZ_VLM_API_KEY", "")
    model = os.environ.get("HZ_VLM_MODEL", "")
    if not (base and key and model):
        print("[vlm_preselect] set HZ_VLM_BASE / HZ_VLM_API_KEY / HZ_VLM_MODEL", file=sys.stderr)
        raise SystemExit(2)

    c = HzClient()
    prep = c.prepare(a.image)
    with urllib.request.urlopen(c.url(prep["image_url"]), timeout=60) as fh:
        raw = fh.read()
    text = vlm_locate.call_vlm(raw, base, key, model, prompt=load_prompt())
    W, H = int(prep["width"]), int(prep["height"])
    import math
    cands = []
    for i in range(max(1, a.samples)):
        if i:
            text = vlm_locate.call_vlm(raw, base, key, model, prompt=load_prompt())
        quad, obj = vlm_locate.parse_quad(text)
        normalized = all(0 <= v <= 1.5 for p in quad for v in p)
        if normalized:
            quad = [[max(0.0, min(1.0, x)) * W, max(0.0, min(1.0, y)) * H] for x, y in quad]
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        area_frac = (w * h) / max(1.0, W * H)
        aspect = w / max(h, 1e-6)
        score = (-abs(math.log(max(area_frac, 1e-6) / 0.55))
                 - 0.5 * abs(math.log(max(aspect, 1e-6))))
        cands.append({"quad": quad, "obj": obj, "reply": text, "normalized": normalized,
                      "area_frac": round(area_frac, 3), "aspect": round(aspect, 3),
                      "score": round(score, 3)})
    best = max(cands, key=lambda c: c["score"])
    quad, obj, normalized = best["quad"], best["obj"], best["normalized"]
    raw_quad = [list(p) for p in quad]
    if a.margin > 0:
        cx = sum(p[0] for p in quad) / 4
        cy = sum(p[1] for p in quad) / 4
        f = 1.0 + a.margin
        quad = [[max(0.0, min(W - 1.0, cx + (p[0] - cx) * f)),
                 max(0.0, min(H - 1.0, cy + (p[1] - cy) * f))] for p in quad]

    outdir = a.outdir or os.path.join(ROOT, "out", "preselect")
    os.makedirs(outdir, exist_ok=True)
    im = Image.open(a.image).convert("RGB")
    im.thumbnail((1200, 1200), Image.LANCZOS)
    s = im.width / W
    d = ImageDraw.Draw(im)
    pts = [(p[0] * s, p[1] * s) for p in quad]
    d.line(pts + [pts[0]], fill=(255, 255, 0), width=5)
    preview = os.path.join(outdir, "window_preview.jpg")
    im.save(preview, quality=92)

    if a.crop:
        xs = [p[0] for p in quad]
        ys = [p[1] for p in quad]
        Image.open(a.image).convert("RGB").crop(
            (int(min(xs)), int(min(ys)), int(max(xs)), int(max(ys)))
        ).save(os.path.join(outdir, "window_crop.jpg"), quality=92)

    res = {"quad": [[round(v, 1) for v in p] for p in quad],
           "raw_quad": [[round(v, 1) for v in p] for p in raw_quad],
           "margin": a.margin,
           "candidates": [{"area_frac": c["area_frac"], "aspect": c["aspect"],
                           "score": c["score"], "quad": [[round(v, 1) for v in p] for p in c["quad"]]}
                          for c in cands],
           "input_size": [W, H], "normalized": normalized,
           "note": obj.get("note", ""), "preview": preview,
           "reply": text}
    with open(os.path.join(outdir, "window.json"), "w", encoding="utf-8") as fh:
        json.dump(res, fh, ensure_ascii=False, indent=1)
    print(json.dumps({k: res[k] for k in ("quad", "input_size", "normalized", "preview")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
