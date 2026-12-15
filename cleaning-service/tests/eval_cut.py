#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Cut-policy regression: 0% / 3% pad complete, 8% pad -> 400 no complete tile."""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from batch_eval import MAT, PAIRS  # noqa: E402

BASE = "http://127.0.0.1:8765"
IMG = {n.split()[0]: os.path.join(MAT, o) for n, o, r, m in PAIRS}["831-1"]
LINES = {"lines": [
    {"p1": [242, 0], "p2": [242, 3072]},
    {"p1": [1490, 0], "p2": [1490, 3072]},
    {"p1": [2732, 0], "p2": [2732, 3072]},
    {"p1": [0, 290], "p2": [3072, 290]},
    {"p1": [0, 1570], "p2": [3072, 1570]},
    {"p1": [0, 2802], "p2": [3072, 2802]},
]}


def call(pad):
    b = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def f(k, v):
        body.extend(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())

    f("lines", json.dumps(LINES))
    f("size", "1024")
    f("pad", pad)
    body.extend(f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"x.jpg\"\r\n"
                f"Content-Type: image/jpeg\r\n\r\n".encode())
    body.extend(open(IMG, "rb").read())
    body.extend(b"\r\n")
    body.extend(f"--{b}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/wall", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main() -> None:
    bad = 0
    for pad, want_code, want_margin in (("0", 200, 0.0), ("0.03", 200, 0.03)):
        code, d = call(pad)
        rep = (d.get("representatives") or [{}])[0]
        cut = rep.get("cut") or {}
        ok = (code == want_code and d.get("X") == 1 and cut.get("status") == "complete"
              and abs(float(cut.get("outward_margin") or 0) - want_margin) < 0.005
              and float(cut.get("inward_cut") or 0) == 0.0)
        print(f"pad {pad:>4}  HTTP {code}  X={d.get('X')}  margin={cut.get('outward_margin')}  "
              f"{'PASS' if ok else 'FAIL'}")
        bad += 0 if ok else 1
    code, d = call("0.08")
    ok = code == 400 and "no complete tile" in str(d.get("error", ""))
    print(f"pad 0.08  HTTP {code}  {'PASS' if ok else 'FAIL'}  {str(d.get('error',''))[:70]}")
    bad += 0 if ok else 1
    print(f"cut policy: {3-bad}/3 pass")
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
