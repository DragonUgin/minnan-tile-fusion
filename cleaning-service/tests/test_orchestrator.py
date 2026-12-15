#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Contract tests for agent/orchestrator.py: VLM gates are mandatory."""
from __future__ import annotations

import os
import sys
import tempfile

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "agent"))
sys.path.insert(0, os.path.join(ROOT, "src"))
import orchestrator as O  # noqa: E402


class BadGeom(O.FakeGeometry):
    def extract(self, image_path, window, seed):
        return {"ok": False, "needs": "needs_lines", "error": "auto lattice failed"}

    def extract_single(self, image_path):
        return {"ok": False, "needs": "needs_lines", "error": "auto lattice failed"}


def make_image():
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    Image.new("RGB", (200, 200), (240, 240, 240)).save(path)
    return path


def case(name, script, geom, want, want_calls=None):
    vlm = O.ScriptedVLM(script)
    res = O.Orchestrator(vlm, geom).run(IMG)
    ok = res.get("status") == want
    if want_calls is not None:
        ok = ok and res.get("vlm_calls") == want_calls
    print(f"{name:>22}  status={res.get('status'):<12} calls={res.get('vlm_calls')}  "
          f"{'PASS' if ok else 'FAIL'}  {str(res.get('reason',''))[:60]}")
    return ok


IMG = make_image()
BASE = {"classify": {"scene": "wall", "cleanable": True}}
SEED = [{"center": [0.5, 0.5]}]
CHECKS = [
    ("no classify", {}, O.FakeGeometry(), "needs_vlm", 1),
    ("not cleanable", {"classify": {"scene": "wall", "cleanable": False}}, O.FakeGeometry(), "rejected", 1),
    ("no seeds key", BASE, O.FakeGeometry(), "needs_vlm", 2),
    ("empty seeds", {**BASE, "seeds": []}, O.FakeGeometry(), "rejected", 2),
    ("verify ok", {**BASE, "seeds": SEED, "verify": {"ok": True}}, O.FakeGeometry(), "ok", 3),
    ("verify missing", {**BASE, "seeds": SEED}, O.FakeGeometry(), "needs_vlm", 3),
    ("verify false", {**BASE, "seeds": SEED, "verify": {"ok": False}}, O.FakeGeometry(), "rejected", 3),
    ("needs lines", {**BASE, "seeds": SEED, "verify": {"ok": True}}, BadGeom(), "needs_lines", 2),
]

bad = 0
for c in CHECKS:
    bad += 0 if case(*c) else 1

# routing: tile_count=1 -> precrop; 2-4 -> region
g1 = O.FakeGeometry()
r1 = O.Orchestrator(O.ScriptedVLM({**BASE, "classify": {"scene": "floor", "tile_count": "1", "cleanable": True},
                                  "seeds": SEED, "verify": {"ok": True}}), g1).run(IMG)
ok1 = r1.get("status") == "ok" and g1.single_calls == 1 and g1.extract_calls == 0
print(f"{'route tile_count=1':>22}  single={g1.single_calls} region={g1.extract_calls}  "
      f"{'PASS' if ok1 else 'FAIL'}")
bad += 0 if ok1 else 1

g2 = O.FakeGeometry()
r2 = O.Orchestrator(O.ScriptedVLM({**BASE, "classify": {"scene": "floor", "tile_count": "2-4", "cleanable": True},
                                  "seeds": SEED, "verify": {"ok": True}}), g2).run(IMG)
ok2 = r2.get("status") == "ok" and g2.extract_calls == 1 and g2.single_calls == 0
print(f"{'route tile_count=2-4':>22}  single={g2.single_calls} region={g2.extract_calls}  "
      f"{'PASS' if ok2 else 'FAIL'}")
bad += 0 if ok2 else 1

print(f"orchestrator: {len(CHECKS)+2-bad}/{len(CHECKS)+2} pass")
os.unlink(IMG)
raise SystemExit(0 if bad == 0 else 1)
