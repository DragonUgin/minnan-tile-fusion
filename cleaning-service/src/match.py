# -*- coding: utf-8 -*-
"""match.py - decide whether a framing-incomplete cell is a piece of a complete tile.

User's inference: a cell cut by the camera frame must be a *part* of one of the
complete patterns on the same surface.  So we take every complete cell as a
template, slide the visible part of the incomplete cell over it (8 dihedral
transforms), and report the best normalised correlation.

numpy + Pillow only.  Uses the FFT NCC from locate.py.
"""
from __future__ import annotations

import json
import os
from typing import Dict, List

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from locate import ncc_map


def _gray(path: str) -> Image.Image:
    return Image.open(path).convert("L")


def _font(size: int):
    for name in ("msyhbd.ttc", "msyh.ttc", "simhei.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            pass
    return ImageFont.load_default()


def prepare_complete(path: str, canvas: int = 256) -> np.ndarray:
    im = _gray(path).resize((canvas, canvas), Image.LANCZOS)
    return np.asarray(im, dtype=np.float32) / 255.0


def prepare_partial(path: str, ref_long: float, canvas: int = 256) -> np.ndarray:
    im = _gray(path)
    f = canvas / max(ref_long, 1.0)
    w = max(1, int(round(im.width * f)))
    h = max(1, int(round(im.height * f)))
    im = im.resize((w, h), Image.LANCZOS)
    return np.asarray(im, dtype=np.float32) / 255.0


def _transforms(a: np.ndarray):
    for k in range(4):
        r = np.rot90(a, k)
        yield f"r{k * 90}", r
        yield f"r{k * 90}+flip", np.fliplr(r)


def _patch_ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum())) + 1e-9
    return float((a * b).sum() / den)


def _placement(border_sides, pw: int, ph: int, canvas: int):
    """Where the visible slice sits inside a full tile.

    A cell cut by the LEFT frame is the RIGHT part of its tile; cut by TOP is the
    BOTTOM part; a top strip spans the full tile width, so x starts at 0.
    """
    x0 = canvas - pw if "left" in border_sides else 0
    y0 = canvas - ph if "top" in border_sides else 0
    return max(0, min(canvas - pw, x0)), max(0, min(canvas - ph, y0))


_ROT = {"left": "bottom", "bottom": "right", "right": "top", "top": "left"}


def _xf_border(sides, name: str):
    s = set(sides or [])
    k = int(name.split("+")[0][1:]) // 90
    for _ in range(k):
        s = {_ROT[x] for x in s}
    if "flip" in name:
        s = {"right" if x == "left" else "left" if x == "right" else x for x in s}
    return s


def match_one(partial: np.ndarray, completes: List[Dict], border_sides=None,
              search: int = 3) -> dict:
    """completes: [{i,j,file,gray}] -> best match dict.

    The *partial* is transformed (8 dihedral) and placed at the position implied
    by its transformed border side; the complete template stays fixed.
    """
    ph, pw = partial.shape
    best = None
    fixed = bool(border_sides)
    for c in completes:
        for name, t in _transforms(c["gray"]):
            k = int(name.split("+")[0][1:]) // 90
            pt = np.rot90(partial, k)
            if "flip" in name:
                pt = np.fliplr(pt)
            pth, ptw = pt.shape
            if pth > t.shape[0] or ptw > t.shape[1]:
                continue
            if fixed:
                bs = _xf_border(border_sides, name)
                x0, y0 = _placement(bs, ptw, pth, t.shape[1])
                for dy in range(-search, search + 1):
                    for dx in range(-search, search + 1):
                        yy, xx = y0 + dy, x0 + dx
                        if yy < 0 or xx < 0 or yy + pth > t.shape[0] or xx + ptw > t.shape[1]:
                            continue
                        score = _patch_ncc(pt, t[yy:yy + pth, xx:xx + ptw])
                        if best is None or score > best["score"]:
                            best = {"i": c["i"], "j": c["j"], "file": c["file"],
                                    "score": round(score, 4), "transform": name,
                                    "offset": [int(xx), int(yy)], "mode": "fixed",
                                    "border_sides_used": sorted(bs)}
            else:
                m = ncc_map(t, pt)
                idx = int(np.argmax(m))
                y, x = divmod(idx, m.shape[1])
                score = float(m[y, x])
                if best is None or score > best["score"]:
                    best = {"i": c["i"], "j": c["j"], "file": c["file"],
                            "score": round(score, 4), "transform": name,
                            "offset": [int(x), int(y)], "mode": "free"}
    return best or {"score": -1.0, "reason": "no_fit"}


def match_cells(cells: List[dict], threshold: float = 0.72, canvas: int = 256) -> dict:
    complete = [c for c in cells if c.get("framing_complete", c.get("complete", True))]
    partial = [c for c in cells if not c.get("framing_complete", c.get("complete", True))]
    if not complete or not partial:
        return {"threshold": threshold, "complete": len(complete), "partial": len(partial),
                "matches": [], "n_same": 0, "n_unmatched": len(partial)}
    ref_long = float(np.median([c.get("native_long", 1000.0) for c in complete]))
    comp = [{"i": c["i"], "j": c["j"], "file": c["file"],
             "gray": prepare_complete(c["file"], canvas)} for c in complete]
    matches = []
    for p in partial:
        part = prepare_partial(p["file"], ref_long, canvas)
        m = match_one(part, comp, border_sides=p.get("border_sides") or [])
        m.update({"pi": p["i"], "pj": p["j"], "pfile": p["file"],
                  "p_native_long": p.get("native_long"), "cut_ratio": p.get("cut_ratio")})
        m["same_pattern"] = bool(m.get("score", -1) >= threshold)
        matches.append(m)
    return {"threshold": threshold, "complete": len(complete), "partial": len(partial),
            "ref_long": round(ref_long, 1),
            "matches": matches,
            "n_same": sum(1 for m in matches if m["same_pattern"]),
            "n_unmatched": sum(1 for m in matches if not m["same_pattern"])}


def contact(matches: List[dict], out: str, thumb: int = 180) -> str:
    rows = len(matches)
    W = 3 * thumb + 4 * 10
    H = rows * (thumb + 30) + 10
    sheet = Image.new("RGB", (W, max(H, 60)), (248, 248, 248))
    d = ImageDraw.Draw(sheet)
    f = _font(15)
    for k, m in enumerate(matches):
        y = 10 + k * (thumb + 30)
        pim = Image.open(m["pfile"]).convert("RGB")
        pim.thumbnail((thumb, thumb), Image.LANCZOS)
        sheet.paste(pim, (10 + (thumb - pim.width) // 2, y + (thumb - pim.height) // 2))
        if m.get("file"):
            cim = Image.open(m["file"]).convert("RGB")
            cim.thumbnail((thumb, thumb), Image.LANCZOS)
            sheet.paste(cim, (20 + thumb + (thumb - cim.width) // 2, y + (thumb - cim.height) // 2))
        tag = f"({m['pi']},{m['pj']}) -> ({m.get('i')},{m.get('j')}) {m.get('score'):.3f} {m.get('transform','')}"
        d.text((10, y + thumb + 4), tag, font=f, fill=(15, 15, 15))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    sheet.save(out)
    return out
