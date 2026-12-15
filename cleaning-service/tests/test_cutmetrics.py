#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Synthetic tests for src/cutmetrics.py — no images, no VLM."""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "src"))
import cutmetrics as C  # noqa: E402

TILE = [[100, 100], [300, 100], [300, 300], [100, 300]]

CASES = []
CASES.append(("exact", TILE, "complete", 0.0, 0.0))
CASES.append(("pad 3%", C.expand_quad(TILE, 0.03), "complete", 0.0, 0.03))
CASES.append(("pad 8%", C.expand_quad(TILE, 0.08), "over_margin", 0.0, 0.08))
CASES.append(("inset 2%", C.expand_quad(TILE, -0.02), "reject_inward", 0.02, 0.0))


def run():
    bad = 0
    for name, crop, want, want_in, want_out in CASES:
        r = C.evaluate(TILE, crop, image_size=(1000, 1000))
        ok = (r["status"] == want and abs(r["inward_cut"] - want_in) < 0.005
              and abs(r["outward_margin"] - want_out) < 0.005)
        print(f"{name:>10}  status={r['status']:<14} in={r['inward_cut']:.3f} "
              f"out={r['outward_margin']:.3f}  {'PASS' if ok else 'FAIL'}")
        bad += 0 if ok else 1
    # frame cut: right half outside
    r = C.evaluate(TILE, TILE, image_size=(200, 400))
    ok = r["status"] == "reject_frame" and abs(r["visible_frac"] - 0.5) < 0.01
    print(f"{'frame 50%':>10}  status={r['status']:<14} visible={r['visible_frac']:.3f}  "
          f"{'PASS' if ok else 'FAIL'}")
    bad += 0 if ok else 1
    print(f"cutmetrics: {len(CASES)+1-bad}/{len(CASES)+1} pass")
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    run()
