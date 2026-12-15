# -*- coding: utf-8 -*-
"""Batch evaluation on the 质量二 manual pre-crops.

For each (original, manual pre-crop) pair:
  1. locate the pre-crop inside the original (multi-scale NCC);
  2. call /v1/rectify with that box + a small inset (inner edge);
  3. compare the result with the reference and build one contact sheet.

The manual pre-crop is the *effect reference* (no perspective correction), so
this answers "does our output look like the reference, but corrected".
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import uuid

from PIL import Image, ImageDraw, ImageFont

ROOT = r"D:\WorkBuddy\2026-09-09-16-21-01\华为ICT大赛_国宝箱项目\17_清洗层智能体"
MAT = r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\爸爸拍摄的素材"
BASE = "http://127.0.0.1:8765"
sys.path.insert(0, os.path.join(ROOT, "src"))
import locate  # noqa: E402
import seams as S  # noqa: E402

PAIRS = [
    ("887 喜园 A", r"五店市喜园\质量二\未清洗\微信图片_20261104193814_887_1.jpg",
     r"五店市喜园\质量二\已人工预裁\微信图片_20261104193814_887_1.png", "A"),
    ("888 喜园 A", r"五店市喜园\质量二\未清洗\微信图片_20261104193815_888_1.jpg",
     r"五店市喜园\质量二\已人工预裁\微信图片_20261104193815_888_1.png", "A"),
    ("889 喜园 A", r"五店市喜园\质量二\未清洗\微信图片_20261104193815_889_1.jpg",
     r"五店市喜园\质量二\已人工预裁\微信图片_20261104193815_889_1.png", "A"),
    ("890 喜园 A", r"五店市喜园\质量二\未清洗\微信图片_20261104193816_890_1.jpg",
     r"五店市喜园\质量二\已人工预裁\微信图片_20261104193816_890_1.png", "A"),
    ("831-1 梧林 A", r"梧林古村落华侨书屋\质量二\未处理\微信图片_20261103231738_831_1.jpg",
     r"梧林古村落华侨书屋\质量二\人工预裁\微信图片_20261103231738_831_1.png", "A"),
    ("861 簪上头 A", r"五店市簪上头\质量二\未清洗\微信图片_20261104193516_861_1.jpg",
     r"五店市簪上头\质量二\已人工预裁\微信图片_20261104193516_861_1.png", "A"),
    ("866 簪上头 A", r"五店市簪上头\质量二\未清洗\微信图片_20261104193518_866_1.jpg",
     r"五店市簪上头\质量二\已人工预裁\微信图片_20261104193518_866_1.png", "A"),
    ("857 簪上头 B", r"五店市簪上头\质量二\未清洗\微信图片_20261104193513_857_1.jpg",
     r"五店市簪上头\质量二\已人工预裁\微信图片_20261104193513_857_1.png", "B"),
    ("191050 金井 B", r"金井镇塘东村中西区95号\质量二\未处理\微信图片_2026-11-05_191050_568.jpg",
     r"金井镇塘东村中西区95号\质量二\已人工预裁\微信图片_2026-11-05_191050_568.png", "B"),
]


def post_propose(image: str) -> dict:
    import uuid
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    with open(image, "rb") as fh:
        body.extend(fh.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/propose", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_rectify(image: str, quad, mode: str, inset: int = 25) -> dict:
    boundary = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def field(name, value):
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(str(value).encode())
        body.extend(b"\r\n")

    field("quad", ",".join(str(v) for p in quad for v in p))
    field("mode", mode)
    field("size", "1024")
    field("tier", "full")
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
    body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
    with open(image, "rb") as fh:
        body.extend(fh.read())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/clean", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return json.loads(resp.read().decode("utf-8"))


def image_path_from_url(url: str) -> str:
    parts = url.strip("/").split("/")  # files / <job> / <name>
    return os.path.join(ROOT, "data", *parts[1:])


def ncc(a: Image.Image, b: Image.Image, size=256) -> float:
    import numpy as np

    def vec(im):
        im = im.convert("L").resize((size, size), Image.LANCZOS)
        v = np.asarray(im, dtype=np.float32)
        v = v - v.mean()
        return v / (np.linalg.norm(v) + 1e-9)

    return float((vec(a) * vec(b)).sum())


def shift_ncc(ref: Image.Image, out: Image.Image, size: int = 256, border: int = 18) -> float:
    """NCC after a small translation search: the manual crop is not tight/centred,
    so a plain resize-compare under-reports a correct result."""
    import numpy as np

    def gray(im):
        return np.asarray(im.convert("L").resize((size, size), Image.LANCZOS), dtype=np.float32) / 255.0

    a = gray(ref)
    b = gray(out)
    tpl = b[border:size - border, border:size - border]
    m = locate.ncc_map(a, tpl)
    return float(m.max())


def edge_ncc(a: Image.Image, b: Image.Image, size=256) -> float:
    """NCC on Sobel magnitude: tolerant to mild geometric/perspective differences."""
    import numpy as np

    def vec(im):
        g = np.asarray(im.convert("L").resize((size, size), Image.LANCZOS), dtype=np.float32)
        gx = np.zeros_like(g)
        gy = np.zeros_like(g)
        gx[:, 1:-1] = g[:, 2:] - g[:, :-2]
        gy[1:-1, :] = g[2:, :] - g[:-2, :]
        m = np.hypot(gx, gy)
        m = m - m.mean()
        return m / (np.linalg.norm(m) + 1e-9)

    return float((vec(a) * vec(b)).sum())


def font(sz):
    for n in ("arialbd.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(n, sz)
        except Exception:
            pass
    return ImageFont.load_default()


def main():
    rows = []
    out_dir = os.path.join(ROOT, "out", "batch_eval")
    os.makedirs(out_dir, exist_ok=True)
    for name, orig_rel, ref_rel, mode in PAIRS:
        orig = os.path.join(MAT, orig_rel)
        ref = os.path.join(MAT, ref_rel)
        loc = locate.locate(orig, ref, work=800)
        box = loc["box"]
        quad = [[box[0], box[1]], [box[2], box[1]], [box[2], box[3]], [box[0], box[3]]]
        pr = post_propose(orig)
        p_cands = pr.get("candidates", [])
        p_ious = [float(S.quad_iou(quad, c["quad"])) for c in p_cands]
        p_best = round(max(p_ious), 4) if p_ious else 0.0
        p_top3 = round(max(p_ious[:3]), 4) if p_ious else 0.0
        r = post_rectify(orig, quad, mode, inset=25)
        out_img = Image.open(image_path_from_url(r["image_url"]))
        ref_img = Image.open(ref).convert("RGB")
        score = ncc(ref_img, out_img)
        e_score = edge_ncc(ref_img, out_img)
        s_ncc = shift_ncc(ref_img, out_img)
        try:
            q_iou = round(S.quad_iou(quad, r["quad"]), 4)
        except Exception:  # noqa: BLE001
            q_iou = None
        residue = (r.get("border_residue") or {}).get("mean")
        if residue is None:
            residue = (r.get("review") or {}).get("border_residue_mean")
        passed = bool(s_ncc >= 0.70 and (q_iou is None or q_iou >= 0.90) and not r["upscaled"])
        edge_tight = bool(residue is not None and residue <= 0.03)
        rows.append({"name": name, "mode": mode, "locate": loc, "result": {
            "width": r["width"], "height": r["height"], "aspect": r["aspect"],
            "upscaled": r["upscaled"], "border_residue": r.get("border_residue"),
            "review": r["review"], "job": r["job"], "quad": r["quad"],
            "framing_complete": r.get("framing_complete")},
            "residue": residue, "edge_tight": edge_tight,
            "ncc_ref": round(score, 4), "edge_ncc": round(e_score, 4),
            "shift_ncc": round(s_ncc, 4),
            "propose_best_iou": p_best, "propose_top3_iou": p_top3,
            "quad_iou": q_iou, "passed": passed,
            "ref_size": list(ref_img.size), "out_path": image_path_from_url(r["image_url"]),
            "ref_path": ref})
        print(f"{name:>18}  {r['width']}x{r['height']}  shift_ncc={s_ncc:.3f}  "
              f"iou={q_iou}  resid={residue}  content={'PASS' if passed else 'FAIL'}  "
              f"tight={edge_tight}  prop_best={p_best:.3f}  prop@3={p_top3:.3f}")

    # contact sheet: reference on the left, our output on the right
    H = 230
    pad = 10
    W = 2 * 300 + 700
    sheet = Image.new("RGB", (W, len(rows) * (H + 26) + pad), (248, 248, 248))
    d = ImageDraw.Draw(sheet)
    f = font(16)
    for i, row in enumerate(rows):
        y = pad + i * (H + 26)
        ref = Image.open(row["ref_path"]).convert("RGB")
        out = Image.open(row["out_path"]).convert("RGB")
        for j, im in enumerate((ref, out)):
            t = im.copy()
            t.thumbnail((290, H), Image.LANCZOS)
            x = pad + j * (300 + 10)
            sheet.paste(t, (x + (290 - t.width) // 2, y + (H - t.height) // 2))
        d.text((pad, y + H + 2), row["name"], font=f, fill=(10, 10, 10))
        d.text((pad + 620, y + H + 2),
               f'{row["result"]["width"]}x{row["result"]["height"]}  '
               f'shift_ncc={row["shift_ncc"]:.3f}  iou={row["quad_iou"]}  '
               f'edge={row["edge_ncc"]:.3f}  '
               f'resid={row["residue"]}  '
               f'{"PASS" if row["passed"] else "FAIL"}  '
               f'tight={"Y" if row["edge_tight"] else "N"}', font=f, fill=(10, 10, 10))
    out_sheet = os.path.join(out_dir, "contact_reference_vs_output.jpg")
    sheet.save(out_sheet, quality=92)
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    n_pass = sum(1 for r in rows if r["passed"])
    n_tight = sum(1 for r in rows if r["edge_tight"])
    mean_shift = sum(r["shift_ncc"] for r in rows) / len(rows)
    ious = [r["quad_iou"] for r in rows if r["quad_iou"] is not None]
    mean_iou = sum(ious) / len(ious) if ious else 0.0
    print(f"content PASS {n_pass}/{len(rows)}  edge-tight {n_tight}/{len(rows)}  "
          f"mean_shift_ncc {mean_shift:.3f}  mean_quad_iou {mean_iou:.3f}")
    n_best90 = sum(1 for r in rows if r["propose_best_iou"] >= 0.90)
    n_top3_90 = sum(1 for r in rows if r["propose_top3_iou"] >= 0.90)
    print(f"propose recall: best>=0.90 {n_best90}/{len(rows)}  top3>=0.90 {n_top3_90}/{len(rows)}")
    print("sheet", out_sheet)


if __name__ == "__main__":
    main()
