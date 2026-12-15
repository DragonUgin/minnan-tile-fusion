#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Reference client for the hua-zhuan cleaning service.

No third-party dependency (urllib only).  The mother agent can copy the two
methods `clean_single` and `clean_wall`, or shell out to this CLI.

Examples
--------
python hz_client.py prepare --image photo.jpg
python hz_client.py seams  --image wall.jpg
python hz_client.py clean  --image photo.jpg --quad "x1,y1,...,x4,y4" --mode A --out brick.png
python hz_client.py grid   --image wall.jpg --lines lines.json --outdir out_wall
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

DEFAULT_BASE = os.environ.get("HZ_BASE", "http://127.0.0.1:8765")
DEFAULT_KEY = os.environ.get("HZ_API_KEY", "")


class HzError(RuntimeError):
    pass


class HzClient:
    def __init__(self, base: str = DEFAULT_BASE, api_key: str = DEFAULT_KEY, timeout: float = 60.0):
        self.base = base.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    # ------------------------------------------------------------------
    # transport
    # ------------------------------------------------------------------
    def _post(self, path: str, image: str, fields: dict) -> dict:
        boundary = "----hz" + uuid.uuid4().hex
        body = bytearray()

        def field(name, value):
            body.extend(f"--{boundary}\r\n".encode())
            body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
            body.extend(str(value).encode("utf-8"))
            body.extend(b"\r\n")

        for k, v in fields.items():
            if v is None:
                continue
            field(k, v)
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="image"; filename="{os.path.basename(image)}"\r\n'.encode())
        body.extend(b"Content-Type: application/octet-stream\r\n\r\n")
        with open(image, "rb") as fh:
            body.extend(fh.read())
        body.extend(b"\r\n")
        body.extend(f"--{boundary}--\r\n".encode())

        req = urllib.request.Request(self.base + path, data=bytes(body),
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}",
                                              **({"X-API-Key": self.api_key} if self.api_key else {})})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:800]
            raise HzError(f"HTTP {e.code} {path}: {detail}") from e
        except urllib.error.URLError as e:
            raise HzError(f"cannot reach {self.base}{path}: {e}") from e

    def url(self, path: str) -> str:
        return self.base + path

    def download(self, path: str, out: str) -> str:
        with urllib.request.urlopen(self.url(path), timeout=self.timeout) as resp:
            data = resp.read()
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "wb") as fh:
            fh.write(data)
        return out

    # ------------------------------------------------------------------
    # endpoints
    # ------------------------------------------------------------------
    def prepare(self, image: str) -> dict:
        return self._post("/v1/prepare", image, {})

    def seams(self, image: str, min_distance: int = 80, max_lines: int = 12) -> dict:
        return self._post("/v1/seams", image, {"min_distance": min_distance, "max_lines": max_lines})

    def zoom(self, image: str, box, scale: float = 2.0, step: int = 25) -> dict:
        b = ",".join(str(v) for v in box) if not isinstance(box, str) else box
        return self._post("/v1/zoom", image, {"box": b, "scale": scale, "step": step})

    def rectify(self, image: str, quad, mode: str = "A", size: int = 1024,
                inset: float = 0, ratio: float = 0, refine: int = 0,
                refine_radius: float = 10) -> dict:
        q = quad if isinstance(quad, str) else ",".join(str(v) for p in quad for v in p)
        return self._post("/v1/rectify", image, {
            "quad": q, "mode": mode, "size": size, "inset": inset,
            "ratio": ratio, "refine": refine, "refine_radius": refine_radius})

    def clean(self, image: str, quad=None, lines=None, mode: str = "A",
              size: int = 1024, tier: str = "full") -> dict:
        fields = {"mode": mode, "size": size, "tier": tier}
        if quad is not None:
            fields["quad"] = quad if isinstance(quad, str) else ",".join(str(v) for p in quad for v in p)
        if lines is not None:
            fields["lines"] = lines if isinstance(lines, str) else json.dumps(lines, ensure_ascii=False)
        return self._post("/v1/clean", image, fields)

    def grid(self, image: str, lines, mode: str = "auto", size: int = 1024) -> dict:
        data = lines if isinstance(lines, str) else json.dumps({"lines": lines}, ensure_ascii=False)
        return self._post("/v1/grid", image, {"lines": data, "mode": mode, "size": size})

    # ------------------------------------------------------------------
    # two recipes the mother agent needs
    # ------------------------------------------------------------------
    def clean_single(self, image: str, quad, mode: str = "A", out_png: str = "", tier: str = "full") -> dict:
        """Single brick: one clean call; report whether the mother agent must re-ask."""
        res = self.clean(image, quad=quad, mode=mode, tier=tier)
        if out_png and res.get("ok"):
            self.download(res["image_url"], out_png)
            res["local_path"] = out_png
        res["advice"] = self._advice(res)
        return res

    def clean_wall(self, image: str, lines, outdir: str = "", mode: str = "auto") -> dict:
        """Wall: grid + shallow pattern groups; download selected cells if asked."""
        res = self.grid(image, lines, mode=mode)
        if outdir and res.get("ok"):
            os.makedirs(outdir, exist_ok=True)
            for c in res.get("cells", []):
                if c.get("framing_complete"):
                    name = os.path.basename(c["url"])
                    self.download(c["url"], os.path.join(outdir, name))
            res["local_dir"] = outdir
        return res

    def wall(self, image: str, lines, outdir: str = "", size: int = 1024, block: int = 1) -> dict:
        """One call: wall image + lines -> X representative tiles (one per pattern)."""
        fields = {"lines": lines if isinstance(lines, str) else json.dumps(lines),
                  "size": size, "block": block}
        res = self._post("/v1/wall", image, fields)
        if outdir and res.get("ok"):
            os.makedirs(outdir, exist_ok=True)
            for rep in res.get("representatives", []):
                name = f"pattern_{rep['pattern_id']}.png"
                self.download(rep["image_url"], os.path.join(outdir, name))
                rep["local_path"] = os.path.join(outdir, name)
            res["local_dir"] = outdir
        return res

    def region(self, image: str, region, lines=None, outdir: str = "", size: int = 1024) -> dict:
        """Branch C: coarse region -> wall pipeline inside it -> representatives."""
        fields = {"region": region if isinstance(region, str) else ",".join(str(v) for v in region),
                  "size": size}
        if lines is not None:
            fields["lines"] = lines if isinstance(lines, str) else json.dumps(lines)
        res = self._post("/v1/region", image, fields)
        if outdir and res.get("ok"):
            os.makedirs(outdir, exist_ok=True)
            for rep in res.get("representatives", []):
                p = os.path.join(outdir, f"pattern_{rep['pattern_id']}.png")
                self.download(rep["image_url"], p)
                rep["local_path"] = p
        return res

    def precrop(self, image: str, outdir: str = "", size: int = 1024, inset: float = 0) -> dict:
        """Branch B: the image is already one tile; normalize the whole frame."""
        res = self._post("/v1/precrop", image, {"size": size, "inset": inset})
        if outdir and res.get("ok"):
            os.makedirs(outdir, exist_ok=True)
            p = os.path.join(outdir, "pattern_0.png")
            self.download(res["representatives"][0]["image_url"], p)
            res["local_path"] = p
        return res

    @staticmethod
    def _advice(res: dict) -> str:
        if not res.get("ok"):
            if res.get("status") == "needs_geometry":
                return "no geometry: use prepare/seams/zoom, then call clean with a quad"
            return "failed: check error/trace"
        if res.get("status") == "ok":
            return "deliver; still eyeball preview/edges"
        return ("partial: inspect preview/edges, re-read corners with zoom or raise inset, "
                "retry once; if still partial deliver best + notes")


# ----------------------------------------------------------------------
# CLI
# ----------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="hua-zhuan cleaning service client")
    ap.add_argument("--base", default=DEFAULT_BASE)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("prepare"); p.add_argument("--image", required=True)
    p = sub.add_parser("seams"); p.add_argument("--image", required=True)
    p = sub.add_parser("zoom"); p.add_argument("--image", required=True); p.add_argument("--box", required=True)
    p.add_argument("--scale", type=float, default=2.0)
    p = sub.add_parser("clean"); p.add_argument("--image", required=True)
    p.add_argument("--quad", default="", help="x1,y1,...,x4,y4")
    p.add_argument("--precrop", default="", help="human pre-crop; located back to a quad (fallback C)")
    p.add_argument("--mode", default="A")
    p.add_argument("--out", default="")
    p = sub.add_parser("grid"); p.add_argument("--image", required=True)
    p.add_argument("--lines", required=True); p.add_argument("--outdir", default="")

    a = ap.parse_args(argv)
    c = HzClient(a.base)
    if a.cmd == "prepare":
        print(json.dumps(c.prepare(a.image), ensure_ascii=False, indent=1))
    elif a.cmd == "seams":
        print(json.dumps(c.seams(a.image), ensure_ascii=False, indent=1))
    elif a.cmd == "zoom":
        print(json.dumps(c.zoom(a.image, a.box, a.scale), ensure_ascii=False, indent=1))
    elif a.cmd == "clean":
        quad, quad_source = a.quad, "manual_quad"
        if a.precrop:
            import os
            import sys
            root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            sys.path.insert(0, os.path.join(root, "src"))
            import locate
            loc = locate.locate(a.image, a.precrop)
            b = loc["box"]
            quad = [[b[0], b[1]], [b[2], b[1]], [b[2], b[3]], [b[0], b[3]]]
            quad_source = "manual_precrop"
        if not quad:
            ap.error("clean needs --quad or --precrop")
        r = c.clean_single(a.image, quad, a.mode, a.out)
        print(json.dumps({"ok": r.get("ok"), "quad_source": quad_source,
                          "status": r.get("status"), "width": r.get("width"), "height": r.get("height"),
                          "aspect": r.get("aspect"), "upscaled": r.get("upscaled"),
                          "chosen_inset": r.get("chosen_inset"), "review": r.get("review"),
                          "notes": r.get("notes"), "advice": r.get("advice"), "local_path": r.get("local_path")},
                         ensure_ascii=False, indent=1))
    elif a.cmd == "grid":
        r = c.clean_wall(a.image, open(a.lines, encoding="utf-8-sig").read(), a.outdir)
        print(json.dumps({"ok": r.get("ok"), "n_cells": r.get("n_cells"), "n_complete": r.get("n_complete"),
                          "n_partial": r.get("n_partial"), "scene_mode": r.get("scene_mode"),
                          "n_kinds": r.get("n_kinds"), "selected": r.get("selected"),
                          "local_dir": r.get("local_dir")}, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
