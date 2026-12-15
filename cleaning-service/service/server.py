#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""HTTP service for the hua-zhuan cleaning layer.

The service is deliberately stateless per request: every call works from the
uploaded original image (requirement §2: re-entrant, no compounding distortion).
It exposes geometry primitives for the mother agent's visual loop and one
composite endpoint for a whole wall (cells + shallow pattern grouping).

Endpoints
---------
GET  /health
POST /v1/prepare    image                      -> size, ruler image (for the VLM to read coordinates)
POST /v1/propose    image                      -> 3 coarse quads + scores (single-brick assist)
POST /v1/seams      image                      -> axis-aligned seam candidates (walls)
POST /v1/zoom       image + box                -> zoom crop (physical seam check)
POST /v1/clean      image + quad [mode]        -> high-level single brick: auto-inset + notes
POST /v1/rectify    image + quad [mode size]   -> rectified brick (A/B) + metrics + notes
POST /v1/grid       image + lines [mode size]  -> cells + pattern groups + overlay/contact sheets
POST /v1/wall       image + lines [mode size]  -> one representative image per pattern (X) + JSON
POST /v1/precrop    image [inset size]         -> branch B: the whole image is one tile
POST /v1/region     image + region [lines]     -> branch C: wall pipeline inside a coarse region
GET  /files/<job>/<name>                       -> generated image

Transport: multipart/form-data or application/json with image_base64.
Auth: if HZ_API_KEY is set, X-API-Key must match.
"""
from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import re
import sys
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlparse

from PIL import Image, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)
sys.path.insert(0, ROOT)

import hz  # noqa: E402
import seams as S  # noqa: E402

OUT_ROOT = os.environ.get("HZ_DATA", os.path.join(ROOT, "data"))
API_KEY = os.environ.get("HZ_API_KEY", "").strip()
HOST = os.environ.get("HZ_HOST", "127.0.0.1")
PORT = int(os.environ.get("HZ_PORT", "8765"))
VERSION = "0.1.0"
# Provisional: valid low-contrast tiles measured 0.177/0.229, a grossly wrong quad 0.033.
# Revisit when more samples are measured.
EDGE_SUPPORT_MIN = 0.10


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def new_job() -> str:
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    os.makedirs(os.path.join(OUT_ROOT, jid), exist_ok=True)
    return jid


def job_dir(jid: str) -> str:
    return os.path.join(OUT_ROOT, jid)


def file_url(jid: str, name: str) -> str:
    return f"/files/{jid}/{name}"


def save_image(data: bytes, jid: str) -> str:
    """Save uploaded bytes; the extension follows the real format."""
    im = Image.open(io.BytesIO(data))
    im = ImageOps.exif_transpose(im)
    fmt = (im.format or "JPEG").upper()
    ext = ".png" if fmt == "PNG" else ".jpg"
    path = os.path.join(job_dir(jid), "input" + ext)
    im.convert("RGB").save(path, quality=95)
    return path


def parse_multipart(body: bytes, content_type: str) -> tuple[dict, dict]:
    m = re.search(r'boundary="?([^";]+)"?', content_type)
    if not m:
        raise ValueError("multipart boundary missing")
    boundary = ("--" + m.group(1)).encode()
    fields: dict[str, str] = {}
    files: dict[str, bytes] = {}
    for chunk in body.split(boundary):
        if chunk in (b"", b"--", b"--\r\n"):
            continue
        if chunk.startswith(b"\r\n"):
            chunk = chunk[2:]
        if chunk.endswith(b"\r\n"):
            chunk = chunk[:-2]
        head, _, data = chunk.partition(b"\r\n\r\n")
        headers = head.decode("latin-1", "replace")
        nm = re.search(r'name="([^"]*)"', headers)
        if not nm:
            continue
        name = nm.group(1)
        if 'filename="' in headers:
            files[name] = data
        else:
            fields[name] = data.decode("utf-8", "replace")
    return fields, files


def parse_json_body(body: bytes) -> tuple[dict, bytes | None]:
    obj = json.loads(body.decode("utf-8-sig"))
    img = None
    b64 = obj.pop("image_base64", None) or obj.pop("image", None)
    if isinstance(b64, str):
        if "," in b64 and b64.strip().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        img = base64.b64decode(b64)
    return obj, img


def run_hz(argv: list[str]) -> dict:
    """Call hz's CLI in-process, capture and parse its JSON result."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = hz.main(argv)
    text = buf.getvalue().strip()
    if rc not in (0, None):
        raise RuntimeError(f"hz failed rc={rc}: {text[:500]}")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"hz produced non-JSON: {text[:500]}") from e


def norm_quad(value) -> list[list[float]]:
    if isinstance(value, str):
        s = value.strip()
        if s.startswith("["):
            value = json.loads(s)
        else:
            nums = [float(v) for v in re.split(r"[,\s;]+", s) if v]
            if len(nums) != 8:
                raise ValueError("quad string needs 8 numbers")
            return [[nums[i], nums[i + 1]] for i in range(0, 8, 2)]
    if isinstance(value, list) and len(value) == 8 and not isinstance(value[0], (list, tuple)):
        return [[float(value[i]), float(value[i + 1])] for i in range(0, 8, 2)]
    if isinstance(value, list) and len(value) == 4:
        return [[float(p[0]), float(p[1])] for p in value]
    raise ValueError("quad must be 8 numbers or 4 [x,y] pairs")


def missing_sides(quad, W: int, H: int, eps: float = 3.0) -> list[str]:
    """Which sides of the quad sit on the image frame (i.e. the brick is cut)."""
    sides = set()
    for x, y in quad:
        if x <= eps:
            sides.add("left")
        if x >= W - eps:
            sides.add("right")
        if y <= eps:
            sides.add("top")
        if y >= H - eps:
            sides.add("bottom")
    return sorted(sides)


def notes_for(meta: dict, mode: str) -> list[str]:
    notes = []
    if mode == "A":
        dev = abs(meta["size"][0] / meta["size"][1] - 1.0) * 100
        if dev > 1.0:
            notes.append(f"比例偏离 1:1 达 {dev:.2f}%（应 ≤1%）")
        else:
            notes.append("A 类比例 1:1 达标")
    if meta.get("upscaled"):
        notes.append("源图像素不足，未做插值放大；长边低于 1024，记未达标")
    elif max(meta["size"]) < 1024:
        notes.append("输出长边低于 1024，记未达标")
    else:
        notes.append("长边 ≥1024 且非插值放大")
    res = meta.get("border_residue", {})
    if res.get("mean", 0) > 0.02:
        notes.append(f"边缘带差异偏高（{res['mean']:.3f}）：可能是砖缝残留，也可能是边缘破损/缺釉；"
                     "按直边处理、不做任何修补，建议看 edges 或加 inset 再收")
    else:
        notes.append("边缘带差异低，砖边基本贴合；破损/缺釉不补，按直边交付")
    return notes


# --------------------------------------------------------------------------
# endpoint implementations
# --------------------------------------------------------------------------
def _vlm_adapter():
    from agent.vlm_adapter import OpenAIVLMAdapter
    return OpenAIVLMAdapter()


def ep_vlm_classify(fields: dict, files: dict) -> dict:
    """Review-only VLM gate; never used as a silent fallback."""
    jid = new_job()
    img_path = save_image(files["image"], jid)
    a = _vlm_adapter()
    if not a.available():
        raise ValueError("needs_vlm: HZ_VLM_BASE/KEY/MODEL not set")
    c = a.classify(img_path)
    if not isinstance(c, dict):
        raise ValueError("needs_vlm: classify returned no valid JSON")
    return {"ok": True, "job": jid, "input_url": file_url(jid, os.path.basename(img_path)),
            "classify": c}


def ep_vlm_seeds(fields: dict, files: dict) -> dict:
    jid = new_job()
    img_path = save_image(files["image"], jid)
    a = _vlm_adapter()
    if not a.available():
        raise ValueError("needs_vlm: HZ_VLM_BASE/KEY/MODEL not set")
    s = a.seeds(img_path, str(fields.get("scene") or ""))
    if s is None:
        raise ValueError("needs_vlm: seeds returned no valid JSON")
    return {"ok": True, "job": jid, "input_url": file_url(jid, os.path.basename(img_path)),
            "seeds": s}


def ep_prepare(fields: dict, files: dict) -> dict:
    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    ruler = hz.draw_ruler(im)
    hz.preview(ruler, os.path.join(job_dir(jid), "ruler.jpg"), max_side=1600)
    hz.draw_percent_grid(im).save(os.path.join(job_dir(jid), "grid.jpg"), quality=92)
    hz.draw_percent_grid(im, step=0.02, max_side=1600).save(
        os.path.join(job_dir(jid), "grid_fine.jpg"), quality=92)
    return {
        "ok": True, "job": jid, "width": im.width, "height": im.height,
        "image_url": file_url(jid, os.path.basename(img_path)),
        "ruler_url": file_url(jid, "ruler.jpg"),
        "grid_url": file_url(jid, "grid.jpg"),
        "grid_fine_url": file_url(jid, "grid_fine.jpg"),
        "hint": "ruler 读像素坐标；grid 是 5% 网格，grid_fine 是 2% 网格（标签 0.1）；先用 grid 粗读，再用 grid_fine 精读。",
    }


def _tile_residue(im, quad, size: int = 256, band: int = 6) -> float:
    import numpy as np
    w, _ = hz.warp_quad(im, quad, size, size)
    a = np.asarray(w.convert("L"), dtype=np.float32) / 255.0
    parts = [
        np.abs(a[:band] - a[band:2 * band]).mean(),
        np.abs(a[-band:] - a[-2 * band:-band]).mean(),
        np.abs(a[:, :band] - a[:, band:2 * band]).mean(),
        np.abs(a[:, -band:] - a[:, -2 * band:-band]).mean(),
    ]
    return float(sum(parts) / 4)


def _peaks(v, min_dist: int, topn: int = 10):
    import numpy as np
    idx = [i for i in range(2, len(v) - 2) if v[i] == v[i - 2:i + 3].max()]
    idx.sort(key=lambda i: -float(v[i]))
    out = []
    for i in idx:
        if all(abs(i - j) >= min_dist for j in out):
            out.append(i)
        if len(out) >= topn:
            break
    return sorted(out)


def _rect_candidates(gx, gy, W: int, H: int):
    """Largest rectangles whose four sides sit on strong long edges (for inset bricks)."""
    import numpy as np
    col = np.abs(gx).mean(axis=0)
    row = np.abs(gy).mean(axis=1)
    xs = _peaks(col, max(8, int(0.04 * W)))
    ys = _peaks(row, max(8, int(0.04 * H)))
    scored = []
    for a in range(len(xs)):
        for b in range(a + 1, len(xs)):
            x0, x1 = sorted((xs[a], xs[b]))
            w = x1 - x0
            if w < 0.25 * W:
                continue
            for c in range(len(ys)):
                for d in range(c + 1, len(ys)):
                    y0, y1 = sorted((ys[c], ys[d]))
                    h = y1 - y0
                    if h < 0.25 * H:
                        continue
                    cx, cy = (x0 + x1) / 2 / W, (y0 + y1) / 2 / H
                    central = max(0.2, 1 - abs(cx - 0.5) - abs(cy - 0.5))
                    edge = float(col[x0] + col[x1] + row[y0] + row[y1])
                    scored.append((w * h / (W * H) * (0.5 + edge) * central, [x0, y0, x1, y1]))
    scored.sort(key=lambda t: -t[0])
    out = []
    for _, box in scored:
        if all(sum(abs(box[i] - o[i]) for i in range(4)) > 0.08 * W for o in out):
            out.append(box)
        if len(out) >= 10:
            break
    return out


def ep_propose(fields: dict, files: dict) -> dict:
    """Stage-1 assist: propose coarse brick quads instead of a blank ruler.

    The VLM still decides which brick is meant; this only removes the "read
    four pixel coordinates from a ruler by eye" step for the common cases.
    """
    from PIL import ImageDraw

    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    W, H = im.size
    gray = S.load_gray(img_path)
    gx, gy = S.gradient_maps(gray)

    def box(m):
        return [[m * W, m * H], [(1 - m) * W, m * H], [(1 - m) * W, (1 - m) * H], [m * W, (1 - m) * H]]

    s = min(W, H) * 0.85
    cx, cy = W / 2, H / 2
    raw = [(f"inset{int(m * 100)}", box(m)) for m in (0.02, 0.05, 0.10, 0.15, 0.20, 0.25)]
    raw += [(f"prop{int(s * 100)}",
             [[(1 - s) * W / 2, (1 - s) * H / 2], [(1 + s) * W / 2, (1 - s) * H / 2],
              [(1 + s) * W / 2, (1 + s) * H / 2], [(1 - s) * W / 2, (1 + s) * H / 2]])
            for s in (0.90, 0.80, 0.70, 0.60)]
    raw += [(f"rect{k + 1}",
             [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]])
            for k, box in enumerate(_rect_candidates(gx, gy, W, H))]
    raw.append(("center", [[cx - s / 2, cy - s / 2], [cx + s / 2, cy - s / 2],
                           [cx + s / 2, cy + s / 2], [cx - s / 2, cy + s / 2]]))
    out = []
    for name, q in raw:
        rr = S.snap_quad_grad(gx, gy, q, radius=60, angle_deg=3, stations=120)
        qq = [[round(float(v), 1) for v in p] for p in rr["quad"]]
        sup = [S.edge_support(gx, gy, qq[i], qq[(i + 1) % 4])["support"] for i in range(4)]
        residue = _tile_residue(im, qq)
        miss = missing_sides(qq, W, H)
        score = float(sum(sup) / 4) - 2.0 * residue - (0.08 if miss else 0.0)
        out.append({"name": name, "quad": qq, "edge_support": [round(x, 3) for x in sup],
                    "residue": round(residue, 4), "score": round(score, 4),
                    "framing_complete": not miss, "missing_sides": miss})
    out.sort(key=lambda c: -c["score"])

    overlay = im.copy()
    overlay.thumbnail((1400, 1400), hz.Image.LANCZOS)
    sc = overlay.width / W
    draw = ImageDraw.Draw(overlay, "RGBA")
    fo = hz.font(16)
    colors = [(255, 40, 40), (30, 160, 255), (30, 190, 80), (230, 160, 20)]
    for k, c in enumerate(out):
        pts = [(p[0] * sc, p[1] * sc) for p in c["quad"]]
        draw.line(pts + [pts[0]], fill=colors[k % len(colors)] + (230,), width=3)
        draw.text((pts[0][0] + 4, pts[0][1] + 4),
                  f'{k + 1}. {c["name"]}  score={c["score"]:.3f}  resid={c["residue"]:.3f}',
                  font=fo, fill=colors[k % len(colors)] + (255,))
    overlay.save(os.path.join(job_dir(jid), "propose.jpg"), quality=92)
    return {"ok": True, "job": jid, "width": W, "height": H,
            "candidates": out,
            "preview_url": file_url(jid, "propose.jpg"),
            "note": ("候选框按边缘支撑/残留打分，只用于单砖特写；"
                     "斜拍/被裁的砖仍需 VLM 用 /v1/prepare 的 ruler 或 /v1/zoom 调角。")}


def ep_rectify(fields: dict, files: dict) -> dict:
    jid = new_job()
    img_path = save_image(files["image"], jid)
    quad = norm_quad(fields.get("quad", ""))
    mode = (fields.get("mode") or "auto").upper()
    if mode not in ("A", "B"):
        st0 = hz.quad_side_stats(quad)
        ar0 = st0["width"] / max(1e-6, st0["height"])
        mode = "A" if 0.92 <= ar0 <= 1.08 else "B"
    size = int(fields.get("size") or 1024)
    ratio = float(fields.get("ratio") or 0)
    inset = float(fields.get("inset") or 0)
    refine = str(fields.get("refine", "0")).lower() in ("1", "true", "yes")
    refine_radius = float(fields.get("refine_radius") or 10)

    gray = S.load_gray(img_path)
    gx, gy = S.gradient_maps(gray)
    coarse = [[round(float(v), 2) for v in p] for p in quad]
    refine_info = None
    if refine:
        rr = S.snap_quad_grad(gx, gy, quad, radius=refine_radius, angle_deg=0.8, stations=120)
        quad = rr["quad"]
        refine_info = {"coarse": coarse, "refined": quad,
                       "edges": [{k: e.get(k) for k in ("offset", "angle_deg", "score")}
                                 for e in rr["edges"]]}
    supports, scores = [], []
    for i in range(4):
        r = S.edge_support(gx, gy, quad[i], quad[(i + 1) % 4])
        supports.append(r["support"])
        scores.append(r["score"])

    out_name = "brick.png"
    out_path = os.path.join(job_dir(jid), out_name)
    preview_path = os.path.join(job_dir(jid), "preview.jpg")
    edges_path = os.path.join(job_dir(jid), "edges.jpg")
    stq = hz.quad_side_stats(quad)
    native = max(stq["width"], stq["height"])
    ssaa = int(fields.get("ssaa") or 0)
    if ssaa <= 0:
        ssaa = 2 if native / max(1, size) >= 1.15 else 1

    argv = ["tile", img_path, "--quad", ",".join(f"{v:g}" for p in quad for v in p),
            "--out", out_path, "--preview", preview_path,
            "--size", str(size), "--mode", mode, "--inset", str(inset), "--ssaa", str(ssaa)]
    if ratio > 0:
        argv += ["--ratio", str(ratio)]
    meta = run_hz(argv)
    hz.edge_strips(hz.load_rgb(img_path), quad, band=55).save(edges_path)

    residue = meta["border_residue"]["mean"]
    ratio_ok = (mode != "A") or abs(meta["size"][0] / meta["size"][1] - 1.0) <= 0.01
    support_mean = round(float(sum(supports) / 4), 3)
    miss = missing_sides(quad, *hz.load_rgb(img_path).size)
    needs_review = bool((not ratio_ok) or meta["upscaled"] or residue > 0.025
                        or support_mean < EDGE_SUPPORT_MIN or miss)
    review = {
        "ratio_ok": ratio_ok,
        "edge_support": supports,
        "edge_support_mean": support_mean,
        "border_residue_mean": residue,
        "framing_complete": not miss,
        "missing_sides": miss,
        "needs_review": needs_review,
    }
    notes = notes_for(meta, mode)
    if miss:
        notes.append(f"砖被画幅裁掉（{'/'.join(miss)}），缺边，按 best effort 交付")
    retry_hint = ""
    if needs_review:
        retry_hint = ("看 edges.jpg：砖缝还在框内就加 inset；角点偏了就 /v1/zoom 到角点附近 2x 重读；"
                      "低对比砖缝不要信自动精修（refine=0）。")
    record = {"endpoint": "rectify", "job": jid, "coarse_quad": coarse, "quad": quad,
              "mode": mode, "size": size, "ratio": ratio, "inset": inset,
              "refine": refine, "result": meta, "review": review}
    with open(os.path.join(job_dir(jid), "job.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return {
        "ok": True, "job": jid, "mode": mode,
        "image_url": file_url(jid, out_name),
        "preview_url": file_url(jid, "preview.jpg"),
        "edges_url": file_url(jid, "edges.jpg"),
        "width": meta["size"][0], "height": meta["size"][1],
        "aspect": meta["aspect"], "upscaled": meta["upscaled"], "ssaa": ssaa,
        "quad": meta["quad"], "quad_stats": meta["quad_stats"],
        "border_residue": meta["border_residue"],
        "review": review, "retry_hint": retry_hint,
        "refine": refine_info,
        "framing_complete": not miss,
        "notes": notes,
    }


def ep_zoom(fields: dict, files: dict) -> dict:
    """Fine ruler crop for a second, zoomed reading of corner coordinates."""
    import math
    from PIL import ImageDraw

    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    W, H = im.size
    box = [float(v) for v in re.split(r"[,\s]+", str(fields.get("box", "")).strip()) if v]
    if len(box) != 4:
        raise ValueError("box needs x0,y0,x1,y1")
    x0, y0, x1, y1 = [int(round(v)) for v in box]
    x0, x1 = sorted((max(0, x0), min(W, x1)))
    y0, y1 = sorted((max(0, y0), min(H, y1)))
    if x1 - x0 < 8 or y1 - y0 < 8:
        raise ValueError("box too small")
    crop = im.crop((x0, y0, x1, y1))
    scale = float(fields.get("scale") or 2.0)
    max_side = int(fields.get("max_side") or 1400)
    scale = max(0.5, min(scale, 4.0))
    if max(crop.size) * scale > max_side:
        scale = max_side / max(crop.size)
    crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.LANCZOS)
    draw = ImageDraw.Draw(crop, "RGBA")
    step = int(fields.get("step") or 50)
    f = hz.font(max(14, min(crop.size) // 32))
    for x in range(int(math.ceil(x0 / step)) * step, x1, step):
        px = (x - x0) * scale
        draw.line([(px, 0), (px, crop.height)], fill=(255, 0, 255, 70), width=1)
        if x % (step * 2) == 0:
            draw.text((px + 2, 2), str(x), font=f, fill=(255, 255, 0))
    for y in range(int(math.ceil(y0 / step)) * step, y1, step):
        py = (y - y0) * scale
        draw.line([(0, py), (crop.width, py)], fill=(0, 255, 255, 70), width=1)
        if y % (step * 2) == 0:
            draw.text((2, py + 1), str(y), font=f, fill=(255, 255, 0))
    name = "zoom.jpg"
    crop.save(os.path.join(job_dir(jid), name), quality=92)
    return {"ok": True, "job": jid, "box": [x0, y0, x1, y1], "scale": round(scale, 3),
            "image_url": file_url(jid, name),
            "hint": "网格标签就是原图像素坐标；在这个视图上读角点，误差应能压到个位数像素。"}


def ep_seams(fields: dict, files: dict) -> dict:
    """Axis-aligned grout-line candidates from a matched-filter projection.

    Guards against the 831 failure mode: printed pattern bands can look like
    seams, but only true grout lines survive as the strongest full-width ridges.
    """
    import math

    import numpy as np
    from PIL import ImageDraw

    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    W, H = im.size
    work = int(fields.get("work") or 1536)
    f = min(1.0, work / max(W, H))
    small = im.resize((max(1, round(W * f)), max(1, round(H * f))), hz.Image.LANCZOS)
    g = np.asarray(small, dtype=np.float32) / 255.0
    g = 0.299 * g[..., 0] + 0.587 * g[..., 1] + 0.114 * g[..., 2]
    method = (fields.get("method") or "ridge").lower()

    def smooth_axis(a, axis, sigma=2.0):
        r = max(1, int(3 * sigma))
        k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2)
        k /= k.sum()
        return np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), axis, a)

    if method == "tophat":
        # morphological top-hat/black-hat: thin bright/dark joints (white cement
        # in a narrow groove).  Port of third_party/seams/methods.py, numpy only.
        gi = np.clip(g * 255.0, 0, 255).astype(np.uint8)
        gi = gi.astype(np.float32)

        def min1d(a, k, axis):
            out = a.copy()
            for s in range(1, k // 2 + 1):
                out = np.minimum(out, np.roll(a, s, axis))
                out = np.minimum(out, np.roll(a, -s, axis))
            return out

        def max1d(a, k, axis):
            out = a.copy()
            for s in range(1, k // 2 + 1):
                out = np.maximum(out, np.roll(a, s, axis))
                out = np.maximum(out, np.roll(a, -s, axis))
            return out

        def thin_profile(axis):
            k = 13
            # a vertical line is thin in x -> filter along x (horizontal kernel)
            ort = 1 if axis == "v" else 0
            op = max1d(min1d(gi, k, ort), k, ort)
            cl = min1d(max1d(gi, k, ort), k, ort)
            resp = np.maximum(gi - op, cl - gi)
            prof = resp.mean(axis=0 if axis == "v" else 1)
            return prof / (prof.max() + 1e-9)

        cols = thin_profile("v")
        rows = thin_profile("h")
    else:
        gs = smooth_axis(g, 0)
        rows = np.abs(gs - 0.5 * (np.roll(gs, 5, axis=0) + np.roll(gs, -5, axis=0))).mean(axis=1)
        cols = np.abs(gs - 0.5 * (np.roll(gs, 5, axis=1) + np.roll(gs, -5, axis=1))).mean(axis=0)

    min_dist = int(fields.get("min_distance") or 80)
    max_n = int(fields.get("max_lines") or 12)

    def pick(v, min_score: float = 0.0):
        cand = []
        for i in range(4, len(v) - 4):
            if v[i] == v[i - 3:i + 4].max():
                cand.append((float(v[i]), i))
        cand.sort(reverse=True)
        out = []
        for val, i in cand:
            if all(abs(i - j) >= min_dist for _, j in out):
                out.append((val, i))
            if len(out) >= max_n:
                break
        out.sort(key=lambda t: t[1])
        top = max([x[0] for x in out], default=1.0) or 1.0
        res = [{"coord": round(i / f, 1), "score": round(val / top, 3)} for val, i in out]
        return [r for r in res if r["score"] >= min_score]

    min_score = 0.22 if method == "tophat" else 0.0
    vertical_all = [{"label": f"V{k + 1}", **c} for k, c in enumerate(pick(cols, min_score))]
    horizontal_all = [{"label": f"H{k + 1}", **c} for k, c in enumerate(pick(rows, min_score))]
    # split image-border lines (they always score high but are not seams).
    # Only a line within ~3px of the frame is a border: on a pre-cropped image the
    # strongest line IS the brick edge sitting on the frame (191050 failure).
    def split(lines, extent):
        inner, border = [], []
        for c in lines:
            (border if (c["coord"] <= 3 or c["coord"] >= extent - 3) else inner).append(c)
        return inner, border

    vertical, vborder = split(vertical_all, W)
    horizontal, hborder = split(horizontal_all, H)
    suggested = {
        "x": [c["coord"] for c in sorted(vertical, key=lambda c: -c["score"])[:3]],
        "y": [c["coord"] for c in sorted(horizontal, key=lambda c: -c["score"])[:3]],
    }
    overlay = im.copy()
    overlay.thumbnail((1500, 1500), hz.Image.LANCZOS)
    sc = overlay.width / W
    draw = ImageDraw.Draw(overlay, "RGBA")
    fo = hz.font(16)
    for c in vertical:
        x = c["coord"] * sc
        draw.line([(x, 0), (x, overlay.height)], fill=(255, 0, 0, 220), width=2)
        draw.text((x + 2, 4), f'{c["label"]}={c["coord"]:.0f}', font=fo, fill=(255, 255, 0))
    for c in horizontal:
        y = c["coord"] * sc
        draw.line([(0, y), (overlay.width, y)], fill=(0, 200, 255, 220), width=2)
        draw.text((4, y + 1), f'{c["label"]}={c["coord"]:.0f}', font=fo, fill=(255, 255, 0))
    overlay.save(os.path.join(job_dir(jid), "seams.jpg"), quality=92)
    return {"ok": True, "job": jid, "width": W, "height": H,
            "vertical": vertical, "horizontal": horizontal,
            "borders": vborder + hborder, "suggested": suggested, "method": method,
            "overlay_url": file_url(jid, "seams.jpg"),
            "note": ("候选线只按横贯画面的细线响应排序；图案白带也可能进候选。"
                     "先看 suggested 三条，再用 /v1/zoom 看线的物理形态（凹槽/白水泥/阴影）定缝。")}


def ep_clean(fields: dict, files: dict) -> dict:
    """High-level entry for the mother agent.

    Given a coarse quad and a processing tier, try several inner-edge insets,
    keep the smallest one that reaches the lowest border residue, and return one
    ready-to-use brick plus the processing notes.  When no geometry is supplied,
    answer `needs_geometry` with the prepare/seams helpers.
    """
    if fields.get("lines"):
        return ep_grid(fields, files)
    if not fields.get("quad"):
        prep = ep_prepare(fields, files)
        seams = ep_seams(fields, files)
        return {"ok": False, "status": "needs_geometry",
                "message": "需要先给四角或砖缝线：单砖特写用 prepare.ruler_url 粗定位、zoom 读四角；"
                           "铺面用 seams.suggested 定横竖缝。单砖不要用 seams 定角（图案线会混进来）。",
                "prepare": prep, "seams": seams}

    import shutil

    jid = new_job()
    img_path = save_image(files["image"], jid)
    quad = norm_quad(fields.get("quad", ""))
    mode = (fields.get("mode") or "auto").upper()
    if mode not in ("A", "B"):
        st0 = hz.quad_side_stats(quad)
        ar0 = st0["width"] / max(1e-6, st0["height"])
        mode = "A" if 0.92 <= ar0 <= 1.08 else "B"
    size = int(fields.get("size") or 1024)
    ratio = float(fields.get("ratio") or 0)
    tier = (fields.get("tier") or "full").lower()
    insets = [0, 8, 16, 24, 32] if tier != "light" else [0]
    st = hz.quad_side_stats(quad)
    native = max(st["width"], st["height"])
    ssaa = int(fields.get("ssaa") or 0)
    if ssaa <= 0:
        # 1966 -> 1024 aliases; 2x supersampling fixes it (perspective report)
        ssaa = 2 if native / max(1, size) >= 1.15 else 1

    gray = S.load_gray(img_path)
    gx, gy = S.gradient_maps(gray)
    attempts = []
    for inset in insets:
        out_path = os.path.join(job_dir(jid), f"cand_{inset}.png")
        argv = ["tile", img_path, "--quad", ",".join(f"{v:g}" for p in quad for v in p),
                "--out", out_path, "--size", str(size), "--mode", mode, "--inset", str(inset),
                "--ssaa", "1"]
        if ratio > 0:
            argv += ["--ratio", str(ratio)]
        meta = run_hz(argv)
        residue = meta["border_residue"]["mean"]
        attempts.append({"inset": inset, "residue": residue, "size": meta["size"],
                         "upscaled": meta["upscaled"], "quad": meta["quad"], "ssaa": ssaa})
    best_res = min(a["residue"] for a in attempts)
    chosen = next(a for a in attempts if a["residue"] <= best_res + 0.004)
    # only the final chosen inset pays the SSAA cost; residue is insensitive to it
    final_path = os.path.join(job_dir(jid), "brick.png")
    argv = ["tile", img_path, "--quad", ",".join(f"{v:g}" for p in quad for v in p),
            "--out", final_path, "--size", str(size), "--mode", mode,
            "--inset", str(chosen["inset"]), "--ssaa", str(ssaa)]
    if ratio > 0:
        argv += ["--ratio", str(ratio)]
    fmeta = run_hz(argv)
    chosen.update({"size": fmeta["size"], "upscaled": fmeta["upscaled"],
                   "quad": fmeta["quad"], "residue": fmeta["border_residue"]["mean"]})
    best_quad = chosen["quad"]
    supports, scores = [], []
    for i in range(4):
        r = S.edge_support(gx, gy, best_quad[i], best_quad[(i + 1) % 4])
        supports.append(r["support"])
        scores.append(r["score"])
    im = hz.load_rgb(img_path)
    brick = hz.load_rgb(os.path.join(job_dir(jid), "brick.png"))
    hz.preview(hz.combined_preview(im, best_quad, brick), os.path.join(job_dir(jid), "preview.jpg"), 1600)
    hz.edge_strips(im, best_quad, band=55).save(os.path.join(job_dir(jid), "edges.jpg"))

    residue = chosen["residue"]
    ratio_ok = (mode != "A") or abs(chosen["size"][0] / chosen["size"][1] - 1.0) <= 0.01
    support_mean = round(float(sum(supports) / 4), 3)
    miss = missing_sides(quad, im.width, im.height)  # coarse quad: inset must not hide a cut edge
    needs_review = bool((not ratio_ok) or chosen["upscaled"] or residue > 0.025
                        or support_mean < EDGE_SUPPORT_MIN or miss)
    review = {"ratio_ok": ratio_ok, "edge_support": supports, "edge_support_mean": support_mean,
              "border_residue_mean": residue, "framing_complete": not miss,
              "missing_sides": miss, "needs_review": needs_review}
    notes = []
    if mode == "A":
        notes.append("A 类比例 1:1 达标" if ratio_ok else "A 类比例偏离 1:1 超过 1%")
    notes.append("长边 ≥1024 且未插值放大" if (max(chosen["size"]) >= 1024 and not chosen["upscaled"])
                 else "长边不足 1024 或发生放大，记未达标")
    notes.append(("边缘带仍有差异，可能是砖缝残留或边缘破损/缺釉；按直边处理、不修补"
                  if residue > 0.025 else "边缘带差异低，砖边基本贴合；破损/缺釉不补"))
    if miss:
        notes.append(f"砖被画幅裁掉（{'/'.join(miss)}），缺边，按 best effort 交付")
    record = {"endpoint": "clean", "job": jid, "tier": tier, "mode": mode, "size": size,
              "coarse_quad": quad, "attempts": attempts, "chosen": chosen, "review": review}
    with open(os.path.join(job_dir(jid), "job.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    return {
        "ok": True, "status": "ok" if not needs_review else "partial",
        "job": jid, "mode": mode, "tier": tier,
        "image_url": file_url(jid, "brick.png"),
        "preview_url": file_url(jid, "preview.jpg"),
        "edges_url": file_url(jid, "edges.jpg"),
        "width": chosen["size"][0], "height": chosen["size"][1],
        "aspect": round(chosen["size"][0] / chosen["size"][1], 4),
        "upscaled": chosen["upscaled"], "quad": best_quad,
        "framing_complete": not miss, "missing_sides": miss,
        "review": review, "attempts": attempts, "chosen_inset": chosen["inset"],
        "ssaa": chosen.get("ssaa", ssaa),
        "retry_hint": ("看 edges：还有缝就换更大的 quad 内收或 zoom 重读角点。"
                       if needs_review else ""),
        "notes": notes,
    }


def ep_grid(fields: dict, files: dict) -> dict:
    jid = new_job()
    img_path = save_image(files["image"], jid)
    raw = fields.get("lines", "")
    lines = json.loads(raw) if isinstance(raw, str) and raw.strip().startswith("{") else raw
    if isinstance(lines, str):
        lines = json.loads(lines)
    if isinstance(lines, list):
        lines = {"lines": lines}
    if "lines" not in lines:
        raise ValueError("lines must contain a 'lines' array")
    lines_path = os.path.join(job_dir(jid), "lines.json")
    with open(lines_path, "w", encoding="utf-8") as fh:
        json.dump(lines, fh, ensure_ascii=False)
    mode = (fields.get("mode") or "auto").lower()
    size = int(fields.get("size") or 1024)
    block = int(fields.get("block") or 1)
    cells_dir = os.path.join(job_dir(jid), "cells")
    contact = os.path.join(job_dir(jid), "contact.jpg")
    cells = run_hz(["cells", img_path, "--spec", lines_path, "--outdir", cells_dir,
                    "--size", str(size), "--contact", contact,
                    "--mode", mode, "--min-side", "120",
                    "--snap", str(fields.get("snap") or 0),
                    "--pad", str(fields.get("pad") or 0)])
    with open(cells["cells_json"], "r", encoding="utf-8") as fh:
        cell_list = json.load(fh)["cells"]
    im_w, im_h = Image.open(img_path).size
    result = {"ok": True, "job": jid, "n_v": cells["n_v"], "n_h": cells["n_h"],
              "width": im_w, "height": im_h,
              "input_url": file_url(jid, os.path.basename(img_path)),
              "block": block, "n_cells": len(cell_list),
              "cells": [{**c, "url": file_url(jid, os.path.relpath(c["file"], job_dir(jid)))} for c in cell_list],
              "contact_url": file_url(jid, "contact.jpg")}
    if len(cell_list) >= 2:
        groups_dir = os.path.join(job_dir(jid), "groups")
        g = run_hz(["groups", "--cells", cells["cells_json"], "--image", img_path,
                    "--outdir", groups_dir, "--block", str(block)])
        result["n_kinds"] = g["n_kinds"]
        result["n_complete"] = g.get("n_complete")
        result["n_partial"] = g.get("n_partial")
        result["scene_mode"] = g.get("scene_mode")
        result["selected"] = g.get("selected", [])
        result["framing_incomplete"] = g.get("framing_incomplete", [])
        result["match_summary"] = g.get("match_summary")
        result["partial_cells"] = result["framing_incomplete"]  # alias
        result["groups"] = g["groups"]
        result["overlay_url"] = file_url(jid, "groups/groups_overlay.png")
        result["group_contact_url"] = file_url(jid, "groups/groups_contact.png")
        result["group_note"] = ("分组是旋转/镜像不变的浅分组，只回答「有几种、各在哪」；"
                                "只用被画幅完整拍到的砖，四周被裁掉的砖在 framing_incomplete 里"
                                "只报位置和裁掉比例，不参与分组。不确定时看 overlay 复核。")
    else:
        result["n_kinds"] = 0
        result["groups"] = []
        result["group_note"] = "少于 2 个完整格，未做分组。"
    with open(os.path.join(job_dir(jid), "job.json"), "w", encoding="utf-8") as fh:
        json.dump({"endpoint": "grid", "job": jid, "mode": mode, "size": size,
                   "lines": lines, "result": result}, fh, ensure_ascii=False, indent=1)
    return result


def _fit_lattice(lines: list, extent: float):
    """Fit one spacing+phase to seam candidates (1D lattice).

    Returns {"spacing","phase","lines","matched"} or None.  Ranked by average
    score of matched lines, then count, then larger spacing (avoids a small
    spacing that matches the same seams plus many pattern bands).
    """
    pts = [(float(x["coord"]), float(x["score"])) for x in lines
           if x.get("score", 0) >= 0.25 and 25 < x["coord"] < extent - 25]
    if len(pts) < 3:
        return None
    coords = [p[0] for p in pts]
    cand = set()
    for i in range(len(coords)):
        for j in range(i + 1, len(coords)):
            d = coords[j] - coords[i]
            for k in range(1, 5):
                sp = d / k
                if 150 <= sp <= extent / 2:
                    cand.add(round(sp, 1))
    best = None
    for sp in cand:
        for ph in {round(x % sp, 1) for x in coords}:
            matched = []
            for x, w in pts:
                k = round((x - ph) / sp)
                if abs(x - (ph + k * sp)) <= max(3, 0.02 * sp):
                    matched.append((x, w))
            if len(matched) >= 3:
                avg = sum(w for _, w in matched) / len(matched)
                key = (round(avg, 3), len(matched), round(sp, 1))
                if best is None or key > best[0]:
                    best = (key, sp, ph, matched)
    if best is None:
        return None
    _, sp, ph, matched = best
    res = [(x - ph - round((x - ph) / sp) * sp) for x, _ in matched]
    ph += sum(r * w for r, (_, w) in zip(res, matched)) / sum(w for _, w in matched)
    out, k = [], 0
    while ph + k * sp < extent:
        v = ph + k * sp
        if v >= 0:
            out.append(round(v, 1))
        k += 1
    return {"spacing": sp, "phase": round(ph, 1), "lines": out,
            "matched": [x for x, _ in matched], "n_matched": len(matched),
            "n_lines": len(out)}


def ep_region(fields: dict, files: dict) -> dict:
    """Branch C: a coarse region (not a per-tile box) -> wall pipeline inside it.

    `region` = "x0,y0,x1,y1" or 8 numbers (quad). Optional `lines` are in the
    CROPPED image's coordinates; if omitted, /v1/wall auto lattice runs.
    """
    import io

    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    W, H = im.size
    raw = [float(v) for v in str(fields.get("region") or "").replace(";", ",").split(",") if v.strip()]
    if len(raw) == 4:
        x0, y0, x1, y1 = raw
    elif len(raw) == 8:
        xs, ys = raw[0::2], raw[1::2]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    else:
        raise ValueError("region needs 4 (bbox) or 8 (quad) numbers")
    x0, y0 = max(0, int(x0)), max(0, int(y0))
    x1, y1 = min(W, int(x1)), min(H, int(y1))
    if x1 - x0 < 80 or y1 - y0 < 80:
        raise ValueError("region too small")
    crop = im.crop((x0, y0, x1, y1))
    buf = io.BytesIO()
    crop.save(buf, "JPEG", quality=92)
    sub = dict(fields)
    sub.pop("region", None)
    wall = ep_wall(sub, {"image": buf.getvalue()})
    reps = []
    for r in wall.get("representatives", []):
        q = [[p[0] + x0, p[1] + y0] for p in r["quad"]]
        reps.append({**r, "quad": q})
    cells = []
    for c in wall.get("cells", []):
        cells.append({**c,
                      "quad": [[p[0] + x0, p[1] + y0] for p in c.get("quad", [])],
                      "crop_quad": [[p[0] + x0, p[1] + y0] for p in c.get("crop_quad", [])]})
    return {"ok": True, "job": wall["job"], "branch": "region",
            "width": W, "height": H,
            "region": [x0, y0, x1, y1], "X": wall.get("X"),
            "representatives": reps, "cells": cells,
            "n_groups": wall.get("n_groups"), "groups": wall.get("groups"),
            "n_complete": wall.get("n_complete"),
            "auto_lines": wall.get("auto_lines"), "lattice": wall.get("lattice"),
            "note": "区域内的代表砖；quad 已映射回原图坐标。"}


def ep_precrop(fields: dict, files: dict) -> dict:
    """Branch B: the image is already one tile; normalize the full frame to 1024.

    No VLM/locate. Optional `inset` shaves a red frame/grout at the image border.
    """
    jid = new_job()
    img_path = save_image(files["image"], jid)
    im = hz.load_rgb(img_path)
    W, H = im.size
    inset = float(fields.get("inset") or 0)
    quad = [[inset, inset], [W - 1 - inset, inset],
            [W - 1 - inset, H - 1 - inset], [inset, H - 1 - inset]]
    st = hz.quad_side_stats(quad)
    ar = st["width"] / max(st["height"], 1e-6)
    mode = "A" if 0.92 <= ar <= 1.08 else "B"
    size = int(fields.get("size") or 1024)
    out_name = "pattern_0.png"
    out_path = os.path.join(job_dir(jid), out_name)
    run_hz(["tile", img_path, "--quad",
            ",".join(f"{float(v):g}" for p in quad for v in p),
            "--out", out_path, "--size", str(size), "--mode", mode, "--ssaa", "2"])
    return {"ok": True, "job": jid, "branch": "precrop", "X": 1,
            "representatives": [{"pattern_id": 0, "quad": quad,
                                 "image_url": file_url(jid, out_name),
                                 "mode": mode, "rotation_deg": 0,
                                 "rotation_status": "tbd",
                                 "note": "整图即一块砖；未做缝检测"}],
            "input_size": [W, H],
            "note": "预裁图分支：默认整图；如边缘有红框/砖缝，用 inset 内收。"}


def ep_wall(fields: dict, files: dict) -> dict:
    """One call: image + optional lines -> seams/grid/cells/groups -> one rep per pattern.

    Branch A of docs/19. If lines are omitted, /v1/seams candidates are used as a
    first-pass lattice (mark `auto_lines=true` in the response so callers can tell).
    """
    fields = dict(fields)
    fields.setdefault("snap", "12")  # 每格先吸附再判完整
    auto_lines = not (fields.get("lines") or "").strip()
    lattice = None
    if auto_lines:
        seams = ep_seams({"work": fields.get("seam_work") or 1536,
                          "method": fields.get("method") or "ridge"},
                         {"image": files["image"]})
        W, H = seams["width"], seams["height"]
        vfit = _fit_lattice(seams.get("vertical") or [], W)
        hfit = _fit_lattice(seams.get("horizontal") or [], H)

        def fit_ok(f):
            # 匹配上的线要占到生成线的一半以上，且线数不能爆炸（09 的过分割）
            return bool(f and f["n_matched"] >= 3 and f["n_lines"] <= 8
                        and f["n_matched"] / max(1, f["n_lines"]) >= 0.5)

        if fit_ok(vfit) and fit_ok(hfit):
            vx, hy = vfit["lines"], hfit["lines"]
            lattice = {"v": vfit, "h": hfit}
        else:
            if str(fields.get("allow_auto_fallback", "0")).lower() not in ("1", "true", "yes"):
                raise ValueError(
                    "auto lattice failed (pattern bands vs grout); pass lines explicitly "
                    "or set allow_auto_fallback=1 to use the low-confidence suggested lines")
            vx = list(seams.get("suggested", {}).get("x") or [])
            hy = list(seams.get("suggested", {}).get("y") or [])
        if len(vx) < 2 or len(hy) < 2:
            raise ValueError("auto seam found too few lines; pass lines explicitly")
        lines = {"lines": [{"p1": [x, 0], "p2": [x, H]} for x in vx]
                          + [{"p1": [0, y], "p2": [W, y]} for y in hy]}
        fields = dict(fields)
        fields["lines"] = json.dumps(lines)
        fields["seam_method"] = seams.get("method")
        fields["seam_suggested"] = seams.get("suggested")
    grid = ep_grid(fields, files)
    jid = grid["job"]
    img_path = os.path.join(job_dir(jid), "input.jpg")
    size = int(fields.get("size") or 1024)
    groups = grid.get("groups") or []
    selected = grid.get("selected") or []
    cells = {(c["i"], c["j"]): c for c in grid.get("cells", [])}
    if not groups or not grid.get("n_complete"):
        raise ValueError("no complete tile after cut/frame checks; "
                         "adjust lines/region or pass a better input")

    reps = []
    for g in groups:
        gid = g.get("group")
        members = [s for s in selected if s.get("group") == gid]
        if not members:
            continue
        best = max(members, key=lambda s: s.get("score") or 0)
        cell = cells.get((best["i"], best["j"]))
        if not cell:
            continue
        q = cell["quad"]
        q_out = cell.get("crop_quad") or q
        st = hz.quad_side_stats(q)
        ar = st["width"] / max(st["height"], 1e-6)
        mode = "A" if 0.92 <= ar <= 1.08 else "B"
        out_name = f"pattern_{gid}.png"
        out_path = os.path.join(job_dir(jid), out_name)
        run_hz(["tile", img_path, "--quad",
                ",".join(f"{float(v):g}" for p in q_out for v in p),
                "--out", out_path, "--size", str(size), "--mode", mode, "--ssaa", "2"])
        reps.append({"pattern_id": gid, "cell": {"i": best["i"], "j": best["j"]},
                     "quad": q, "crop_quad": q_out, "cut": cell.get("cut"),
                     "image_url": file_url(jid, out_name),
                     "score": best.get("score"), "group_size": len(g.get("cells") or []),
                     "mode": mode, "rotation_deg": 0, "rotation_status": "tbd",
                     "note": "代表砖：组内完整砖按 中心/面积/清晰度 选一"})

    result = {"ok": True, "job": jid, "branch": "wall", "X": len(reps),
              "width": grid.get("width"), "height": grid.get("height"),
              "input_url": grid.get("input_url"),
              "auto_lines": auto_lines, "lattice": lattice,
              "representatives": reps,
              "cells": [{"i": c.get("i"), "j": c.get("j"), "quad": c.get("quad"),
                         "crop_quad": c.get("crop_quad"), "cut": c.get("cut"),
                         "complete": c.get("framing_complete"),
                         "aspect": c.get("aspect"), "native_long": c.get("native_long")}
                        for c in cells.values()],
              "n_groups": len(groups), "n_complete": grid.get("n_complete"),
              "n_partial": grid.get("n_partial"),
              "groups": [{"pattern_id": g.get("group"),
                          "cells": [[m.get("i"), m.get("j")] for m in (g.get("cells") or [])]}
                         for g in groups],
              "note": ("每种纹样只交一块代表；同纹样（含旋转/镜像）不重复交。"
                       "旋转方向暂未统一（rotation_status=tbd）。")}
    with open(os.path.join(job_dir(jid), "wall.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=1)
    return result


# --------------------------------------------------------------------------
# HTTP plumbing
# --------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    server_version = f"hz-clean/{VERSION}"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    def _send(self, code: int, body: bytes, ctype: str = "application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: dict):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def _read_body(self) -> tuple[dict, dict]:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        ctype = self.headers.get("Content-Type", "")
        if ctype.startswith("multipart/form-data"):
            fields, files = parse_multipart(body, ctype)
            return fields, files
        if ctype.startswith("application/json"):
            obj, img = parse_json_body(body)
            files = {"image": img} if img else {}
            return obj, files
        raise ValueError(f"unsupported content type: {ctype}")

    def _auth_ok(self) -> bool:
        if not API_KEY:
            return True
        return self.headers.get("X-API-Key", "") == API_KEY

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self._json(200, {"ok": True, "version": VERSION, "service": "hz-clean"})
            return
        if path in ("/", "/review") or path.startswith("/review/"):
            page = os.path.join(ROOT, "web", "review.html")
            try:
                with open(page, "rb") as fh:
                    data = fh.read()
            except OSError:
                self._json(404, {"ok": False, "error": "review page not found"})
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if path.startswith("/files/"):
            self._serve_file(path)
            return
        self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self._auth_ok():
            self._json(401, {"ok": False, "error": "invalid or missing X-API-Key"})
            return
        path = urlparse(self.path).path
        try:
            fields, files = self._read_body()
            if "image" not in files or not files["image"]:
                raise ValueError("image file is required")
            t0 = time.time()
            if path == "/v1/vlm/classify":
                res = ep_vlm_classify(fields, files)
            elif path == "/v1/vlm/seeds":
                res = ep_vlm_seeds(fields, files)
            elif path == "/v1/prepare":
                res = ep_prepare(fields, files)
            elif path == "/v1/propose":
                res = ep_propose(fields, files)
            elif path == "/v1/seams":
                res = ep_seams(fields, files)
            elif path == "/v1/zoom":
                res = ep_zoom(fields, files)
            elif path == "/v1/clean":
                res = ep_clean(fields, files)
            elif path == "/v1/rectify":
                res = ep_rectify(fields, files)
            elif path == "/v1/grid":
                res = ep_grid(fields, files)
            elif path == "/v1/wall":
                res = ep_wall(fields, files)
            elif path == "/v1/precrop":
                res = ep_precrop(fields, files)
            elif path == "/v1/region":
                res = ep_region(fields, files)
            else:
                self._json(404, {"ok": False, "error": "not found"})
                return
            res["elapsed_s"] = round(time.time() - t0, 2)
            self._json(200, res)
        except Exception as e:  # noqa: BLE001
            self._json(400, {"ok": False, "error": str(e),
                             "trace": traceback.format_exc(limit=3)})

    def _serve_file(self, path: str):
        rel = unquote(path[len("/files/"):])
        safe = os.path.normpath(os.path.join(OUT_ROOT, rel))
        if not safe.startswith(os.path.abspath(OUT_ROOT)):
            self._json(403, {"ok": False, "error": "forbidden"})
            return
        if not os.path.isfile(safe):
            self._json(404, {"ok": False, "error": "file not found"})
            return
        ctype = "image/jpeg"
        if safe.lower().endswith(".png"):
            ctype = "image/png"
        elif safe.lower().endswith(".json"):
            ctype = "application/json; charset=utf-8"
        with open(safe, "rb") as fh:
            data = fh.read()
        self._send(200, data, ctype)


def main():
    os.makedirs(OUT_ROOT, exist_ok=True)
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"hz-clean {VERSION} listening on http://{HOST}:{PORT}  data={OUT_ROOT}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
