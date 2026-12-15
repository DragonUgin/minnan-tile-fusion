# -*- coding: utf-8 -*-
"""Qwen 四角清洗链（正式流水线）。

流程：
  1. Qwen 在 JPG 上选一块砖的四个角（1000×1000 网格，换算到 JPG 像素）；
  2. 按四角裁出不规则四边形；
  3. 选择最贴合该砖真实边缘的一条底边；
  4. 旋转，使这条底边水平；
  5. 按水平底边把四边形变形为正方形；
  6. 输出四步对比图。

用法：
  python pipeline/qwen_quad_clean.py --image photo.jpg --outdir out/case1
  python pipeline/qwen_quad_clean.py --image photo.jpg --outdir out/case1 --size 1024
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import math
import os
import re
import sys
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent
API_BASE = "https://cn-beijing.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions"
MODEL = "qwen3.8-flash"

PROMPT = """这张照片里有彩绘花砖墙面。请找出一块"最小物理方格砖"，给出四个角和底边。
要求：
- 一块砖 = 相邻两条横砖缝和两条竖砖缝围成的最小方格；
- 框内只能有一个主花纹，不能跨砖缝取 2x2 拼花；
- 四角必须落在四条砖缝的交点上，不要把框缩到图案内部；
- 四角按顺时针：左上、右上、右下、左下；
- 底边 = 这块砖最贴合真实砖缝、位于下方的那一条边，用这条边的两个端点表示；
- 把整张图看成 1000x1000 坐标系，左上 (0,0)，右下 (1000,1000)；所有坐标是 0 到 1000 的整数。
只输出 JSON：
{"quad":[[x1,y1],[x2,y2],[x3,y3],[x4,y4]],
 "bottom":[[bx1,by1],[bx2,by2]],
 "reason":"..."}"""


# ---------- Qwen ----------
def get_key() -> str:
    key = os.environ.get("DASHSCOPE_API_KEY") or os.environ.get("QWEN_API_KEY")
    if key:
        return key
    p = BASE_DIR / "deploy" / "qwen.key"
    if p.exists():
        return p.read_text(encoding="utf-8-sig").strip()
    raise SystemExit("缺少 Qwen Key：设置 DASHSCOPE_API_KEY/QWEN_API_KEY，"
                     "或把 deploy/qwen.key.example 复制为 deploy/qwen.key 并填写")


def qwen_call(image_path: Path, key: str, timeout: int = 600) -> str:
    im = Image.open(image_path).convert("RGB")
    im.thumbnail((1024, 1024), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    b64 = base64.b64encode(buf.getvalue()).decode()
    payload = {
        "model": MODEL,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]}],
        "enable_thinking": False,
        "stream": False,
    }
    req = urllib.request.Request(
        API_BASE, data=json.dumps(payload).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode())
    return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""


def parse_json(text: str) -> dict:
    s = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if not m:
        raise SystemExit("Qwen 没有返回 JSON：" + text[:500])
    return json.loads(m.group(0))


# ---------- geometry ----------
def order_quad(q: np.ndarray) -> np.ndarray:
    s = q.sum(1); d = q[:, 0] - q[:, 1]
    return np.array([q[np.argmin(s)], q[np.argmax(d)], q[np.argmax(s)], q[np.argmin(d)]], np.float32)


def edge_support(gray: np.ndarray, quad: np.ndarray) -> list[float]:
    gx = np.abs(np.diff(gray.astype(np.float32), axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray.astype(np.float32), axis=0, prepend=gray[:1, :]))
    mag = np.hypot(gx, gy)
    scores = []
    for i in range(4):
        p, q = quad[i], quad[(i + 1) % 4]
        n = max(16, int(np.linalg.norm(q - p) / 2))
        xs = np.linspace(p[0], q[0], n); ys = np.linspace(p[1], q[1], n)
        vals = []
        for x, y in zip(xs, ys):
            xi, yi = int(round(x)), int(round(y))
            if 0 <= yi < mag.shape[0] and 0 <= xi < mag.shape[1]:
                vals.append(mag[yi, xi])
        scores.append(float(np.mean(vals)) if vals else 0.0)
    return scores


def pick_bottom(quad: np.ndarray, bottom_pts, scores: list[float]) -> tuple[np.ndarray, np.ndarray, int]:
    """优先用 Qwen 给的底边；它必须与 quad 的一条边重合。否则取最低边。"""
    if bottom_pts and len(bottom_pts) == 2:
        b = np.array(bottom_pts, np.float32)
        for i in range(4):
            e = np.array([quad[i], quad[(i + 1) % 4]], np.float32)
            # 端点匹配（允许顺序相反）
            d1 = min(np.linalg.norm(b[0] - e[0]) + np.linalg.norm(b[1] - e[1]),
                     np.linalg.norm(b[0] - e[1]) + np.linalg.norm(b[1] - e[0]))
            if d1 < 0.05 * (np.linalg.norm(quad[2] - quad[0]) + 1):
                p, q = quad[i], quad[(i + 1) % 4]
                if q[0] < p[0]:
                    p, q = q, p
                return p, q, i
    # 回退：真实位于下方的那条边
    mid_y = [(quad[i][1] + quad[(i + 1) % 4][1]) / 2 for i in range(4)]
    i = int(np.argmax(mid_y))
    p, q = quad[i], quad[(i + 1) % 4]
    if q[0] < p[0]:
        p, q = q, p
    return p, q, i


def find_coeffs(dst, src):
    m = []
    for p1, p2 in zip(dst, src):
        m.append([p1[0], p1[1], 1, 0, 0, 0, -p2[0] * p1[0], -p2[0] * p1[1]])
        m.append([0, 0, 0, p1[0], p1[1], 1, -p2[1] * p1[0], -p2[1] * p1[1]])
    A = np.matrix(m, dtype=float)
    B = np.array(src, dtype=float).reshape(8)
    return np.array(np.dot(np.linalg.inv(A.T * A) * A.T, B)).reshape(8)


def checker(size, block=32):
    h, w = size
    a = np.zeros((h, w, 3), np.uint8) + 238
    for y in range(0, h, block):
        for x in range(0, w, block):
            if (x // block + y // block) % 2:
                a[y:y + block, x:x + block] = 208
    return a


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--size", type=int, default=1024)
    ap.add_argument("--key", default="")
    ap.add_argument("--no-steps", action="store_true")
    a = ap.parse_args()

    image_path = Path(a.image)
    outdir = Path(a.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    stem = outdir.name or "tile"

    text = qwen_call(image_path, a.key or get_key())
    print("QWEN:", text)
    obj = parse_json(text)
    quad1000 = np.array(obj["quad"], np.float32)
    bottom1000 = obj.get("bottom") or []

    im = Image.open(image_path).convert("RGB")
    W, H = im.size
    scale = np.array([W, H], np.float32)
    quad = order_quad(quad1000 / 1000.0 * scale)
    bottom_pts = []
    if bottom1000 and len(bottom1000) == 2:
        bottom_pts = (np.array(bottom1000, np.float32) / 1000.0 * scale).tolist()

    arr = np.array(im)
    gray = np.array(im.convert("L"))
    scores = edge_support(gray, quad)
    p, q, idx = pick_bottom(quad, bottom_pts, scores)
    angle = math.degrees(math.atan2(float(q[1] - p[1]), float(q[0] - p[0])))

    # step1
    s1 = arr.copy()
    overlay = s1.copy()
    pts_i = quad.astype(np.int32)
    ImageDraw.Draw(Image.fromarray(overlay))  # noop, keep import
    from PIL import ImageDraw as _ID
    ov = Image.fromarray(overlay); dr = _ID.Draw(ov)
    dr.line([tuple(x) for x in pts_i] + [tuple(pts_i[0])], fill=(0, 255, 255), width=max(2, W // 600))
    dr.line([tuple(p.astype(int)), tuple(q.astype(int))], fill=(255, 40, 40), width=max(4, W // 350))
    s1 = np.array(Image.blend(im, ov, 0.35))
    s1i = Image.fromarray(s1); dr = _ID.Draw(s1i)
    r = max(5, W // 300)
    for i, pt in enumerate(pts_i):
        dr.ellipse([pt[0] - r, pt[1] - r, pt[0] + r, pt[1] + r], fill=(0, 255, 0))
        dr.text((pt[0] + r + 2, pt[1] - r), str(i + 1), fill=(0, 255, 0))
    s1i.save(outdir / f"{stem}_step1_quad.png")

    # step2 irregular quad on checkerboard
    x0, y0 = np.floor(quad.min(0)).astype(int)
    x1, y1 = np.ceil(quad.max(0)).astype(int)
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(W, x1), min(H, y1)
    crop = arr[y0:y1, x0:x1]
    mask = Image.new("L", (x1 - x0, y1 - y0), 0)
    _ID.Draw(mask).polygon([tuple(v) for v in (quad - [x0, y0])], fill=255)
    bg = Image.fromarray(checker((y1 - y0, x1 - x0)))
    s2 = Image.composite(Image.fromarray(crop), bg, mask)
    s2.save(outdir / f"{stem}_step2_quadcrop.png")

    # step3 rotate so bottom edge horizontal
    center = tuple(np.mean(quad, axis=0))
    rot = im.rotate(angle, resample=Image.BICUBIC, center=center, expand=False, fillcolor=(25, 25, 25))
    rq = []
    th = math.radians(-angle)
    for x, y in quad:
        dx, dy = x - center[0], y - center[1]
        rq.append((center[0] + dx * math.cos(th) - dy * math.sin(th),
                   center[1] + dx * math.sin(th) + dy * math.cos(th)))
    s3 = rot.copy(); dr = _ID.Draw(s3)
    dr.line(rq + [rq[0]], fill=(0, 255, 255), width=max(2, W // 600))
    dr.line([tuple(p), tuple(q)], fill=(255, 40, 40), width=1)
    s3.save(outdir / f"{stem}_step3_rotated.png")

    # step4 warp quad -> square using baseline
    size = a.size
    # 目标矩形：底边在下、水平；正方形
    dst = [(0, 0), (size - 1, 0), (size - 1, size - 1), (0, size - 1)]
    coeffs = find_coeffs(dst, [tuple(v) for v in quad])
    s4 = im.transform((size, size), Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    s4.save(outdir / f"{stem}_step4_square.png")

    if not a.no_steps:
        PW, PH = 760, 620
        sheet = Image.new("RGB", (PW * 2 + 40, (PH + 60) * 2 + 40), (245, 245, 242))
        dr = _ID.Draw(sheet)
        try:
            font = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 26)
        except OSError:
            font = ImageFont.load_default()
        panels = [
            ("1 原图 + Qwen 四角 + 底边", Image.open(outdir / f"{stem}_step1_quad.png")),
            ("2 按四角裁出不规则四边形", s2),
            ("3 底边旋转到水平", s3),
            ("4 按水平底边变形为正方形", s4),
        ]
        for i, (label, img) in enumerate(panels):
            x = 20 + (i % 2) * (PW + 20)
            y = 20 + (i // 2) * (PH + 60)
            dr.text((x, y), label, font=font, fill=(20, 20, 20))
            f = img.convert("RGB"); f.thumbnail((PW - 10, PH - 10), Image.LANCZOS)
            sheet.paste(f, (x + (PW - f.width) // 2, y + 45))
        sheet.save(outdir / f"{stem}_steps.png")

    print(json.dumps({
        "ok": True,
        "quad_px": quad.tolist(),
        "bottom_px": [p.tolist(), q.tolist()],
        "bottom_edge_index": idx,
        "angle": angle,
        "out": str(outdir / f"{stem}_step4_square.png"),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
