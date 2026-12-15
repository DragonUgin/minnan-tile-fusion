# -*- coding: utf-8 -*-
"""识别层服务：REST + MCP + 单页 demo，只用标准库。

启动：
    python -m tileid.server --port 8000
接口：
    GET  /                     单页 demo（拖图识别）
    GET  /health               健康检查
    GET  /openapi.json         OpenAPI 3.0（给 AgentArts 插件/工具用）
    POST /v1/identify          图片 → 款/配色；支持 multipart、raw image、json base64
    POST /v1/search            文本 → 候选款
    GET  /v1/thumb/{code}.jpg  缩略图
    POST /mcp                  MCP（JSON-RPC 2.0，streamable HTTP）
"""
from __future__ import annotations

import argparse
import base64
import io
import json
import os
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tileid import engine, curation

ROOT = engine.DB_ROOT
HERE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSION = "0.6.1"
TOKEN = os.environ.get("TILEID_TOKEN", "")
MAX_UPLOAD = 20 * 1024 * 1024


# ---------------------------------------------------------------- helpers

def _json(obj, code=200):
    body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    return code, {"Content-Type": "application/json; charset=utf-8"}, body


def parse_multipart(body: bytes, boundary: str):
    """极简 multipart 解析，只取第一个文件字段。"""
    out = {}
    sep = b"--" + boundary.encode()
    for part in body.split(sep):
        if b"\r\n\r\n" not in part:
            continue
        head, data = part.split(b"\r\n\r\n", 1)
        if data.endswith(b"\r\n"):
            data = data[:-2]
        name = None
        for line in head.split(b"\r\n"):
            if b"content-disposition" in line.lower():
                for seg in line.decode("utf-8", "ignore").split(";"):
                    seg = seg.strip()
                    if seg.startswith("name="):
                        name = seg[5:].strip('"')
        if name and (name == "file" or name == "image"):
            out[name] = data
    return out


_CODEMAP = None


def _thumb(code: str):
    """按款号/档号返回 320px 展示图。

    **不依赖库原片**（交付包里没有库）：优先用 index/kuan_meta.json 里记的基准图文件名，
    去 index/thumbs/ 找同名 .jpg；找不到再看用户投稿的外挂库。
    """
    from tileid.core import img_path
    km = _kuan_meta_cached()
    rec_file = None
    if "-" not in code:                       # 款号
        m = km.get(code)
        if m:
            rec_file = m.get("file")
    else:                                     # 档号（或档号前缀）
        for k, v in km.items():
            codes = v.get("codes") or []
            if code in codes or v.get("base_code") == code:
                rec_file = v.get("file")
                break
        if rec_file is None:
            for k, v in km.items():
                if any(c.startswith(code) for c in (v.get("codes") or [])):
                    rec_file = v.get("file")
                    break
    if rec_file:
        base = os.path.basename(rec_file)
        stem = os.path.splitext(base)[0]
        for tp in (os.path.join(engine.INDEX_DIR, "thumbs", stem + ".jpg"),
                   os.path.join(engine.INDEX_DIR, "thumbs", base)):
            if os.path.exists(tp):
                return open(tp, "rb").read()
        # 有库原片时兜底渲染
        p = img_path(engine.DB_ROOT, rec_file, "")
        if os.path.isfile(p):
            im = Image.open(p).convert("RGB")
            im.thumbnail((320, 320))
            b = io.BytesIO(); im.save(b, "JPEG", quality=85)
            return b.getvalue()
    # 用户投稿款（901 起）：外挂库
    kuan = code.split("-")[0]
    d = os.path.join(curation.EXTRA_LIB, "款" + kuan)
    if os.path.isdir(d):
        for f in sorted(os.listdir(d)):
            if f.lower().endswith((".png", ".jpg", ".jpeg")):
                im = Image.open(os.path.join(d, f)).convert("RGB")
                im.thumbnail((320, 320))
                b = io.BytesIO(); im.save(b, "JPEG", quality=85)
                return b.getvalue()
    return None


_KM_CACHE = {"t": None, "d": {}}


def _kuan_meta_cached():
    """带缓存的 kuan_meta（审批入库会重写这个文件，用 mtime 判断失效）。"""
    p = os.path.join(engine.INDEX_DIR, "kuan_meta.json")
    try:
        mt = os.path.getmtime(p)
    except OSError:
        return {}
    if _KM_CACHE["t"] != mt:
        try:
            _KM_CACHE["d"] = json.load(open(p, encoding="utf-8"))
            _KM_CACHE["t"] = mt
        except Exception:
            return {}
    return _KM_CACHE["d"]


OPENAPI = {
    "openapi": "3.0.3",
    "info": {"title": "闽南花砖识别层", "version": VERSION,
             "description": "把清洗层输出的最小单位图，识别为库中某款花砖（款 + 配色 + 置信）。"},
    "servers": [{"url": "/"}],
    "paths": {
        "/v1/identify": {
            "post": {
                "operationId": "identifyTile",
                "summary": "识别一块花砖",
                "requestBody": {"required": True, "content": {
                    "multipart/form-data": {"schema": {
                        "type": "object",
                        "properties": {"file": {"type": "string", "format": "binary"}},
                        "required": ["file"]}},
                    "application/json": {"schema": {
                        "type": "object",
                        "properties": {"image_base64": {"type": "string"}},
                        "required": ["image_base64"]}},
                }},
                "responses": {"200": {"description": "识别结果", "content": {
                    "application/json": {"schema": {"type": "object"}}}}},
            }
        },
        "/v1/search": {
            "post": {
                "operationId": "searchTiles",
                "summary": "用一句话找花砖（如“玫瑰纹”“大象”）",
                "requestBody": {"required": True, "content": {
                    "application/json": {"schema": {
                        "type": "object",
                        "properties": {"query": {"type": "string"},
                                       "top_k": {"type": "integer", "default": 5}},
                        "required": ["query"]}}}},
                "responses": {"200": {"description": "候选款列表"}},
            }
        },
        "/health": {"get": {"operationId": "health", "summary": "健康检查",
                            "responses": {"200": {"description": "ok"}}}},
        "/v1/contribute": {
            "post": {
                "operationId": "contributeTile",
                "summary": "投稿一块库里没有的花砖（进人工审批队列）",
                "requestBody": {"required": True, "content": {
                    "application/json": {"schema": {
                        "type": "object",
                        "properties": {"image_base64": {"type": "string"},
                                       "text": {"type": "string", "description": "用户对该砖的描述"}},
                        "required": ["image_base64"]}}}},
                "responses": {"200": {"description": "投稿记录（含最像的已有款，防重复入库）"}},
            }
        },
        "/v1/pending": {"get": {"operationId": "listPending", "summary": "待审批列表（需鉴权）",
                                "responses": {"200": {"description": "ok"}}}},
        "/v1/approve": {"post": {"operationId": "approveContribution",
                                 "summary": "通过审批 → 分配款号入库（需鉴权）",
                                 "responses": {"200": {"description": "ok"}}}},
        "/v1/reject": {"post": {"operationId": "rejectContribution",
                                "summary": "拒绝投稿（需鉴权）",
                                "responses": {"200": {"description": "ok"}}}},
    },
}

MCP_TOOLS = [
    {
        "name": "identify_tile",
        "description": "识别一张闽南花砖照片（清洗层输出的最小单位图）。返回款式编号、配色、置信度与候选列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "image_base64": {"type": "string", "description": "PNG/JPEG 的 base64（可带 data:image/png;base64, 前缀）"},
                "top_k": {"type": "integer", "description": "返回候选数，默认 5"},
            },
            "required": ["image_base64"],
        },
    },
    {
        "name": "search_tiles",
        "description": "找花砖：可只给文字（颜色/构图/题材），也可同时给一张图（图文融合，图为主、字为辅）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "用户的描述（可为空，但不能与 image 同时为空）"},
                "image_base64": {"type": "string", "description": "可选：配合文字一起检索的图片"},
                "top_k": {"type": "integer", "description": "返回候选数，默认 5"},
            },
            "required": [],
        },
    },
]


def mcp_dispatch(req: dict) -> dict:
    mid = req.get("id")
    method = req.get("method")
    params = req.get("params") or {}

    def ok(result):
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def err(code, msg):
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": msg}}

    if method == "initialize":
        return ok({"protocolVersion": "2024-11-05",
                   "capabilities": {"tools": {}},
                   "serverInfo": {"name": "minnan-tile-id", "version": VERSION}})
    if method in ("notifications/initialized", "initialized"):
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return ok({"tools": MCP_TOOLS})
    if method == "ping":
        return ok({})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "identify_tile":
                b64 = args.get("image_base64", "")
                if "," in b64[:64]:
                    b64 = b64.split(",", 1)[1]
                data = base64.b64decode(b64)
                res = engine.identify_image(data, int(args.get("top_k", 5)))
            elif name == "search_tiles":
                b64 = args.get("image_base64") or ""
                if "," in b64[:64]:
                    b64 = b64.split(",", 1)[1]
                if b64:
                    res = engine.search_fused(base64.b64decode(b64),
                                              args.get("query", ""), int(args.get("top_k", 5)))
                else:
                    res = engine.search_text(args.get("query", ""), int(args.get("top_k", 5)))
            else:
                return err(-32601, f"unknown tool: {name}")
        except Exception as e:
            return err(-32000, f"{type(e).__name__}: {e}")
        return ok({"content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}],
                   "isError": False})
    return err(-32601, f"unknown method: {method}")


from . import webui, webui_label
DEMO_HTML = webui.DEMO_HTML
ADMIN_HTML = webui.ADMIN_HTML
LABEL_HTML = webui_label.LABEL_HTML



class Handler(BaseHTTPRequestHandler):
    server_version = "tileid/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if os.environ.get("TILEID_QUIET") != "1":
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---- 基础
    def _send(self, code, headers, body):
        self.send_response(code)
        headers = dict(headers)
        headers.setdefault("Access-Control-Allow-Origin", "*")
        headers.setdefault("Access-Control-Allow-Headers", "Content-Type, Authorization")
        headers.setdefault("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        headers["Content-Length"] = str(len(body))
        for k, v in headers.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _auth(self):
        if not TOKEN:
            return True
        got = (self.headers.get("Authorization") or "").replace("Bearer ", "")
        if got != TOKEN:
            self._send(401, {"Content-Type": "application/json"}, b'{"ok":false,"error":"unauthorized"}')
            return False
        return True

    def do_OPTIONS(self):
        self._send(204, {}, b"")

    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        try:
            if p in ("/", "/index.html"):
                return self._send(200, {"Content-Type": "text/html; charset=utf-8"},
                                  DEMO_HTML.encode("utf-8"))
            if p == "/health":
                m = engine.index_meta()
                return self._send(*_json({"ok": True, "service": "tileid", "version": VERSION,
                                          "index_version": m.get("version"),
                                          "patterns": len(m.get("patterns", [])),
                                          "rights_mode": rights_mode(),
                                          "t": __import__("time").time()}))
            if p == "/openapi.json":
                return self._send(*_json(OPENAPI))
            if p.startswith("/v1/thumb/"):
                code = p.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                b = _thumb(code)
                if b is None:
                    return self._send(*_json({"ok": False, "error": "not found"}, 404))
                return self._send(200, {"Content-Type": "image/jpeg", "Cache-Control": "max-age=3600"}, b)
            if p == "/v1/selfcheck":
                return self._send(*_json(selfcheck()))
            if p == "/admin":
                return self._send(200, {"Content-Type": "text/html; charset=utf-8"},
                                  ADMIN_HTML.encode("utf-8"))
            if p == "/label":
                return self._send(200, {"Content-Type": "text/html; charset=utf-8"},
                                  LABEL_HTML.encode("utf-8"))
            if p == "/v1/label/list":
                return self._send(*_json(label_list()))
            if p == "/v1/pending":
                if not self._auth():
                    return
                return self._send(*_json({"ok": True, "items": curation.list_pending("pending")}))
            if p == "/v1/curation_stats":
                if not self._auth():
                    return
                return self._send(*_json(dict(curation.stats(), ok=True)))
            if p.startswith("/data/"):          # 审批页要看投稿原图（只放行这两个目录）
                rel = p.lstrip("/")
                fp = os.path.normpath(os.path.join(HERE_DIR, rel))
                allowed = (os.path.join(curation.PENDING), os.path.join(curation.EXTRA_LIB))
                if fp.startswith(tuple(allowed)) and os.path.isfile(fp):
                    ext = os.path.splitext(fp)[1].lower()
                    ct = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(ext, "application/octet-stream")
                    return self._send(200, {"Content-Type": ct}, open(fp, "rb").read())
                return self._send(*_json({"ok": False, "error": "forbidden"}, 403))
            return self._send(*_json({"ok": False, "error": "not found"}, 404))
        except Exception:
            traceback.print_exc()
            return self._send(*_json({"ok": False, "error": "internal"}, 500))

    def do_POST(self):
        u = urlparse(self.path)
        p = u.path
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            return self._send(*_json({"ok": False, "error": "payload too large"}, 413))
        body = self.rfile.read(n) if n else b""
        ctype = (self.headers.get("Content-Type") or "").lower()
        try:
            if p == "/mcp":
                req = json.loads(body.decode("utf-8"))
                if isinstance(req, list):
                    resp = [mcp_dispatch(r) for r in req]
                else:
                    resp = mcp_dispatch(req)
                payload = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                accept = (self.headers.get("Accept") or "")
                if "text/event-stream" in accept:          # 兼容要求 SSE 的客户端
                    return self._send(200, {"Content-Type": "text/event-stream",
                                            "Cache-Control": "no-cache"},
                                      b"event: message\ndata: " + payload + b"\n\n")
                return self._send(200, {"Content-Type": "application/json; charset=utf-8"}, payload)
            if p == "/v1/identify":
                if not self._auth():
                    return
                img = None
                if ctype.startswith("multipart/form-data"):
                    bnd = ctype.split("boundary=")[1].strip().strip('"')
                    fields = parse_multipart(body, bnd)
                    img = fields.get("file") or fields.get("image")
                elif ctype.startswith("image/"):
                    img = body
                else:
                    d = json.loads(body.decode("utf-8") or "{}")
                    b64 = d.get("image_base64") or d.get("image") or ""
                    if "," in b64[:64]:
                        b64 = b64.split(",", 1)[1]
                    img = base64.b64decode(b64) if b64 else None
                if not img:
                    return self._send(*_json({"ok": False, "error": "no image"}, 400))
                t0 = __import__("time").time()
                r = engine.identify_image(img, int(parse_qs(u.query).get("top_k", ["5"])[0]))
                r["elapsed_ms"] = int((__import__("time").time() - t0) * 1000)
                return self._send(*_json(r))
            if p == "/v1/search":
                # 支持三种：只给文字 / 只给图 / 图文一起（图文融合）
                query, img, d = "", None, {}
                if ctype.startswith("multipart/form-data"):
                    bnd = ctype.split("boundary=")[1].strip().strip('"')
                    f = parse_multipart(body, bnd)
                    img = f.get("file") or f.get("image")
                    query = (f.get("query") or f.get("text") or b"").decode("utf-8", "ignore")
                    d = {"query": query, "top_k": (f.get("top_k") or b"5").decode("utf-8", "ignore")}
                else:
                    d = json.loads(body.decode("utf-8") or "{}")
                    query = d.get("query", "") or ""
                    b64 = d.get("image_base64") or d.get("image") or ""
                    if "," in str(b64)[:64]:
                        b64 = str(b64).split(",", 1)[1]
                    if b64:
                        img = base64.b64decode(b64)
                topk = int(d.get("top_k", 5))
                if img:
                    r = engine.search_fused(img, query, topk,
                                            float(d.get("w_image", 0.70)),
                                            float(d.get("w_text", 0.30)))
                else:
                    r = engine.search_text(query, topk)
                return self._send(*_json(r))
            if p == "/v1/contribute":
                img = None
                text = ""
                if ctype.startswith("multipart/form-data"):
                    bnd = ctype.split("boundary=")[1].strip().strip('"')
                    f = parse_multipart(body, bnd)
                    img = f.get("file") or f.get("image")
                    text = (f.get("text") or b"").decode("utf-8", "ignore")
                else:
                    d = json.loads(body.decode("utf-8") or "{}")
                    text = d.get("text") or ""
                    b64 = d.get("image_base64") or d.get("image") or ""
                    if "," in b64[:64]:
                        b64 = b64.split(",", 1)[1]
                    img = base64.b64decode(b64) if b64 else None
                if not img:
                    return self._send(*_json({"ok": False, "error": "no image"}, 400))
                return self._send(*_json(dict(curation.submit(img, text), ok=True)))
            if p == "/v1/label/save":
                if not self._auth():
                    return
                from tileid import attrs as A
                d = json.loads(body.decode("utf-8") or "{}")
                kuan = str(d.get("kuan") or "").strip()
                if not kuan:
                    return self._send(*_json({"ok": False, "error": "缺少 kuan"}, 400))
                tags = d.get("tags")
                if isinstance(tags, str):
                    tags = [t for t in tags.replace("，", ",").split(",")]
                cur = A.save_extra(HERE_DIR, kuan, tags=tags, name=d.get("name"))
                engine.reload()          # 让文字检索立即用上新标签
                return self._send(*_json(dict(cur, ok=True, kuan=kuan)))
            if p in ("/v1/approve", "/v1/reject"):
                if not self._auth():
                    return
                d = json.loads(body.decode("utf-8") or "{}")
                pid = d.get("id") or ""
                if p == "/v1/approve":
                    tags = d.get("tags") or []
                    if isinstance(tags, str):
                        tags = [t for t in tags.replace("，", ",").split(",") if t.strip()]
                    r = curation.approve(pid, d.get("kuan"), tags, d.get("name") or "", d.get("note") or "")
                else:
                    r = curation.reject(pid, d.get("reason") or "")
                return self._send(*_json(r))
            return self._send(*_json({"ok": False, "error": "not found"}, 404))
        except Exception as e:
            traceback.print_exc()
            return self._send(*_json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 400))


def rights_mode() -> str:
    # public = 当前索引只含可公开素材；internal = 含"仅内部/外部参照"素材
    try:
        meta = {}
        p = os.path.join(engine.INDEX_DIR, "kuan_meta.json")
        if os.path.isfile(p):
            meta = json.load(open(p, encoding="utf-8"))
        if meta and all(v.get("public_ok") for v in meta.values()):
            return "public"
    except Exception:
        pass
    return "internal"


def label_list():
    """标注页数据：款号 + 缩略图 + 已有标签 + 自动属性（颜色/对称/边框）。"""
    from tileid import attrs as A
    table, extra = engine.attribute_table()
    meta = {}
    p = os.path.join(engine.INDEX_DIR, "kuan_meta.json")
    if os.path.isfile(p):
        meta = json.load(open(p, encoding="utf-8"))
    items = []
    for kuan in sorted(set(table) | set(meta)):
        a = table.get(kuan) or {}
        m = meta.get(kuan) or {}
        e = extra.get(kuan) or {}
        items.append({
            "kuan": kuan,
            "thumb_url": m.get("thumb_url") or ("/v1/thumb/%s.jpg" % kuan),
            "tags": e.get("tags") or [],
            "name": e.get("name") or "",
            "colors": a.get("colors") or m.get("color_names") or [],
            "places": m.get("places") or [],
            "n_images": m.get("n_images"),
            "sym": a.get("sym"), "border": a.get("border"),
        })
    done = sum(1 for x in items if x["tags"])
    return {"ok": True, "items": items, "total": len(items), "labeled": done}


def selfcheck():
    """自检。**不依赖库原片**——交付包里没有 `花砖库_编号版_20261119/`。

    三项：
      index   结构索引可加载、款数正常
      thumbs  缩略图齐全（配色比对读它；缺了会在结果进 top3 时抛错）
      image_io 图像往返（优先用缩略图，没有就内存合成一张，绝不因缺文件而失败）
    """
    out = {"ok": True, "checks": []}
    try:
        m = engine.index_meta()
        out["checks"].append({"name": "index", "ok": bool(m.get("patterns")),
                              "version": m.get("version"), "patterns": len(m.get("patterns", []))})
    except Exception as e:
        out["ok"] = False
        out["checks"].append({"name": "index", "ok": False, "error": str(e)})

    # 缩略图：配色比对的参考源（发包必带）
    try:
        n = len([f for f in os.listdir(engine.THUMB_DIR)
                 if f.lower().endswith((".png", ".jpg", ".jpeg"))])
        ok = n > 0
        out["checks"].append({"name": "thumbs", "ok": ok, "count": n,
                              "dir": os.path.relpath(engine.THUMB_DIR, os.path.dirname(ROOT))})
        if not ok:
            out["ok"] = False
    except Exception as e:
        out["ok"] = False
        out["checks"].append({"name": "thumbs", "ok": False, "error": str(e)})

    # 图像往返：先找缩略图，找不到就用内存合成图，保证"没有库原片也能过"
    try:
        from tileid.core import load_image
        p, src = None, "synthetic"
        try:
            for f in sorted(os.listdir(engine.THUMB_DIR)):
                if f.lower().endswith((".png", ".jpg", ".jpeg")):
                    p, src = os.path.join(engine.THUMB_DIR, f), "thumbs/" + f
                    break
        except Exception:
            pass
        if p is None and os.path.isdir(ROOT):
            for d in sorted(os.listdir(ROOT)):
                if d.startswith("款"):
                    fs = [f for f in os.listdir(os.path.join(ROOT, d))
                          if f.lower().endswith((".png", ".jpg"))]
                    if fs:
                        p, src = os.path.join(ROOT, d, fs[0]), "db/" + fs[0]
                        break
        if p:
            im = load_image(p)
        else:
            from PIL import Image as _Img
            im = load_image(_Img.new("RGB", (256, 256), (200, 60, 60)))
        out["checks"].append({"name": "image_io", "ok": True,
                              "size": list(im.size), "src": src})
    except Exception as e:
        out["ok"] = False
        out["checks"].append({"name": "image_io", "ok": False, "error": str(e)})
    return out



def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    mode = rights_mode()
    print(f"tileid {VERSION} on http://127.0.0.1:{a.port}  (demo: /  api: /v1/identify  mcp: /mcp)")
    if mode != "public":
        print("  [i] 当前索引 rights_mode=internal：含'仅内部/外部参照'素材，"
              "仅限内部演示；对外部署请改用 index_public（见 README）")
    else:
        print("  [i] 当前索引 rights_mode=public：只含可公开素材")
    srv.serve_forever()


if __name__ == "__main__":
    main()
