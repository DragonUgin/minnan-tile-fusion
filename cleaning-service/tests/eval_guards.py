#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Guard regression: auto wall must FAIL LOUDLY on strong-pattern scenes.

Expected:
  831 auto   -> 200, X=1 (control)
  115805 auto-> 400, error contains "auto lattice failed"
  09 auto    -> 400, same
  10 auto    -> 400, same

Exit code 0 only when every case matches.
"""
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
X09 = (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
       r"\01_10-18_鼓浪屿\09_福建路_警察署旁\MVIMG_20261018_135319.jpg")
X10 = (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
       r"\01_10-18_鼓浪屿\10_福建路_海天堂构\MVIMG_20261018_140311.jpg")
X115 = (r"C:\Users\Admin（无密码）\Desktop\花砖素材资源\厦门之行_整理后"
        r"\01_10-18_鼓浪屿\06_安海路25号-福州路-鼓浪屿杨家园\MVIMG_20261018_115805.jpg")


def wall(image: str):
    b = "----hz" + uuid.uuid4().hex
    body = bytearray()

    def f(k, v):
        body.extend(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())

    f("size", "1024")
    body.extend(f"--{b}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"x.jpg\"\r\n"
                f"Content-Type: image/jpeg\r\n\r\n".encode())
    body.extend(open(image, "rb").read())
    body.extend(b"\r\n")
    body.extend(f"--{b}--\r\n".encode())
    req = urllib.request.Request(f"{BASE}/v1/wall", data=bytes(body),
                                 headers={"Content-Type": f"multipart/form-data; boundary={b}"})
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main() -> None:
    m831 = {n.split()[0]: os.path.join(MAT, o) for n, o, r, m in PAIRS}["831-1"]
    cases = [
        ("831 auto", m831, 200, None),
        ("115805 auto", X115, 400, "auto lattice failed"),
        ("09 auto", X09, 400, "auto lattice failed"),
        ("10 auto", X10, 400, "auto lattice failed"),
    ]
    bad = 0
    for name, img, want_code, want_err in cases:
        code, d = wall(img)
        ok = code == want_code
        if want_err:
            ok = ok and want_err in str(d.get("error", ""))
        else:
            ok = ok and d.get("X") == 1
        print(f"{name:>14}  HTTP {code}  X={d.get('X')}  {'PASS' if ok else 'FAIL'}  "
              f"{str(d.get('error', ''))[:70]}")
        bad += 0 if ok else 1
    print(f"guards: {len(cases)-bad}/{len(cases)} pass")
    raise SystemExit(0 if bad == 0 else 1)


if __name__ == "__main__":
    main()
