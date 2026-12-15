#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Unit tests for the VLM adapter's JSON gating (no network)."""
from __future__ import annotations

import os
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "agent"))
import vlm_adapter as V  # noqa: E402


def make_img():
    fd, p = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (64, 64), (200, 200, 200)).save(p)
    return p


IMG = make_img()


def A(text):
    return V.OpenAIVLMAdapter("b", "k", "m", call_fn=lambda *a, **k: text)


CASES = [
    ("classify ok", A('{"scene":"wall","tile_count":"1","cleanable":true,"confidence":0.8}').classify(IMG),
     {"scene": "wall", "tile_count": "1", "cleanable": True, "confidence": 0.8, "reason": ""}),
    ("classify bad count", A('{"scene":"wall","tile_count":"3","cleanable":true}').classify(IMG),
     {"scene": "wall", "tile_count": None, "cleanable": True, "confidence": None, "reason": ""}),
    ("classify bad scene", A('{"scene":"table","cleanable":true}').classify(IMG), None),
    ("classify bad bool", A('{"scene":"wall","cleanable":"yes"}').classify(IMG), None),
    ("seeds ok", A('{"seeds":[{"center":[0.5,0.5],"bbox":[0.2,0.2,0.8,0.8]}]}').seeds(IMG, "wall"),
     [{"center": [0.5, 0.5], "bbox": [0.2, 0.2, 0.8, 0.8], "desc": ""}]),
    ("seeds empty", A('{"seeds":[]}').seeds(IMG, "wall"), None),
    ("seeds pixel bbox", A('{"seeds":[{"center":[0.5,0.5],"bbox":[10,10,90,90]}]}').seeds(IMG, "wall"),
     [{"center": [0.5, 0.5], "bbox": None, "desc": ""}]),
    ("seeds full bbox", A('{"seeds":[{"center":[0.5,0.5],"bbox":[0,0,1,1]}]}').seeds(IMG, "wall"),
     [{"center": [0.5, 0.5], "bbox": None, "desc": ""}]),
    ("verify ok", A('{"ok":true,"reason":"single tile"}').verify(IMG, IMG, {}),
     {"ok": True, "reason": "single tile", "pattern_group": None}),
    ("verify bad", A('{"ok":"yes"}').verify(IMG, IMG, {}), None),
    ("fenced json", V.extract_json('```json\n{"a":1}\n```'), {"a": 1}),
]


def main():
    bad = 0
    for name, got, want in CASES:
        ok = got == want
        print(f"{name:>18}  {'PASS' if ok else 'FAIL'}  got={str(got)[:90]}")
        bad += 0 if ok else 1
    print(f"vlm_adapter: {len(CASES)-bad}/{len(CASES)} pass")
    os.unlink(IMG)
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
