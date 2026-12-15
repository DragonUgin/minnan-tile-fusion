# -*- coding: utf-8 -*-
"""投稿 / 审批 / 入库（新款闭环）。

流程
    用户: identify 得到 novel（或 candidate 但都不对）
      → POST /v1/contribute  传图 + 一句话描述
      → 落到 data/_pending/<id>.json + 原图，状态 pending
      → 自动抽出可算属性（颜色/构图/边框/对称/繁复），并给出"最像的 3 个已有款"（防重复入库）
    管理员: GET /v1/pending → 看候选 → POST /v1/approve 或 /v1/reject
      → approve 时分配款号（901 起，9xx 表示"用户投稿待归并"），
        图落到 data/library_extra/款XXX/，模板追加到 index/extra_templates.npz，
        属性合并进 data/attributes_extra.json，**立即生效**（engine.reload()）

为什么不直接写进 `花砖库_编号版_20261119/`：
    那个库是只读快照（有授权与编号规则）。投稿用"外挂库"叠加，
    既不动原库，也随时能整批导出/回滚。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time

import numpy as np

from .core import fingerprint, load_image, list_db_lines
from . import attrs as A

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(HERE, "data")
PENDING = os.path.join(DATA, "_pending")
EXTRA_LIB = os.path.join(DATA, "library_extra")
INDEX_DIR = os.environ.get("TILEID_INDEX", os.path.join(HERE, "index"))
EXTRA_NPZ = os.path.join(INDEX_DIR, "extra_templates.npz")
EXTRA_ATTR = os.path.join(DATA, "attributes_extra.json")

KUAN_BASE = 901          # 用户投稿款号从这里起


# ---------------------------------------------------------------- 基础

def _ensure():
    for d in (PENDING, EXTRA_LIB, os.path.join(PENDING, "img")):
        os.makedirs(d, exist_ok=True)


def _paths(pid: str):
    return (os.path.join(PENDING, pid + ".json"),
            os.path.join(PENDING, "img", pid + ".png"))


def _write_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default if default is not None else {}


# ---------------------------------------------------------------- 投稿

def submit(image_bytes: bytes, text: str = "", source: str = "web",
           extra: dict | None = None) -> dict:
    """收一张图 + 一句话描述，进待审队列。返回记录（含"最像的已有款"）。"""
    _ensure()
    h = hashlib.sha1(image_bytes).hexdigest()[:10]
    pid = "%s-%s" % (time.strftime("%Y%m%d%H%M%S"), h)
    jp, ip = _paths(pid)
    with open(ip, "wb") as fh:
        fh.write(image_bytes)

    im = load_image(ip)
    # 自动属性（能算的先算，省得管理员手填）
    try:
        at = A.extract(im)
    except Exception as e:
        at = {"error": "%s: %s" % (type(e).__name__, e)}

    # 防重复：跟已有库比一遍，给出最像的 3 个
    cands = []
    try:
        from . import engine
        r = engine.identify_image(im, top_k=3)
        cands = [{"pattern_id": c["pattern_id"], "structure": c["structure"],
                  "thumb_url": c.get("thumb_url")} for c in r.get("candidates", [])]
        near = r.get("pattern")
    except Exception:
        near = None

    rec = {
        "id": pid,
        "status": "pending",
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        "text": (text or "").strip(),
        "source": source,
        "image": os.path.relpath(ip, HERE).replace("\\", "/"),
        "size": list(im.size),
        "auto_attrs": at,
        "nearest": cands,
        "suggest": ("可能已有同款：%s（结构 %.2f）" % (near["id"], near["structure"])
                    if near and near.get("structure", 0) >= 0.45 else "未发现明显同款"),
        "extra": extra or {},
        "kuan": None,
    }
    _write_json(jp, rec)
    return rec


def list_pending(status: str | None = "pending") -> list:
    _ensure()
    out = []
    for f in sorted(os.listdir(PENDING)):
        if not f.endswith(".json"):
            continue
        r = _read_json(os.path.join(PENDING, f), {})
        if not r:
            continue
        if status and r.get("status") != status:
            continue
        out.append(r)
    out.sort(key=lambda x: x.get("created", ""), reverse=True)
    return out


def get(pid: str) -> dict:
    jp, _ = _paths(pid)
    return _read_json(jp, {})


def _next_kuan() -> str:
    used = set()
    try:
        for c, _f in list_db_lines(engine_db()):
            used.add(c.split("-")[0])
    except Exception:
        pass
    try:
        for f in os.listdir(EXTRA_LIB):
            if f.startswith("款"):
                used.add(f[1:])
    except Exception:
        pass
    nums = [int(x) for x in used if x.isdigit()]
    base = max([KUAN_BASE - 1] + [n for n in nums if n >= KUAN_BASE] )
    return "%03d" % (base + 1)


def engine_db() -> str:
    from . import engine
    return engine.DB_ROOT


# ---------------------------------------------------------------- 审批

def approve(pid: str, kuan: str | None = None, tags=None, name: str = "",
            note: str = "") -> dict:
    """通过：分配款号 → 图入库外挂库 → 模板与属性增量更新 → 立即生效。"""
    _ensure()
    rec = get(pid)
    if not rec:
        return {"ok": False, "error": "记录不存在: %s" % pid}
    if rec.get("status") == "approved":
        return {"ok": False, "error": "已通过，款号 %s" % rec.get("kuan")}

    kuan = (kuan or "").strip() or _next_kuan()
    code = "%s-1-900-00-1" % kuan
    dstdir = os.path.join(EXTRA_LIB, "款" + kuan)
    os.makedirs(dstdir, exist_ok=True)
    src = os.path.join(HERE, rec["image"].replace("/", os.sep))
    dst = os.path.join(dstdir, code + ".png")
    shutil.copyfile(src, dst)

    # 1) 模板追加
    im = load_image(dst)
    fp = fingerprint(im)
    T = patterns = files = None
    if os.path.isfile(EXTRA_NPZ):
        z = np.load(EXTRA_NPZ, allow_pickle=True)
        T, patterns, files = z["T"], [str(x) for x in z["patterns"]], [str(x) for x in z["files"]]
    T = fp[None] if T is None else np.concatenate([T, fp[None]], 0)
    patterns = [kuan] if patterns is None else patterns + [kuan]
    files = [code + ".png"] if files is None else files + [code + ".png"]
    np.savez_compressed(EXTRA_NPZ, T=T.astype(np.float32),
                        patterns=np.array(patterns), files=np.array(files))

    # 2) 属性 + 人工标签
    extra = _read_json(EXTRA_ATTR, {})
    at = dict(rec.get("auto_attrs") or {})
    at["file"] = code + ".png"
    at["n_images"] = 1
    # 颜色从图里算（不能拿用户/管理员的题材标签当颜色，否则文本检索会乱）
    try:
        sw = A.palette_of_image(im, 5)
        at["swatch"] = sw
        at["colors"] = list(dict.fromkeys(A.color_name(x) for x in sw))[:2]
    except Exception:
        at.setdefault("swatch", [])
        at.setdefault("colors", [])
    extra[kuan] = {"tags": list(tags or []), "name": name, "note": note,
                   "source": "user", "from_pending": pid}
    _write_json(EXTRA_ATTR, extra)

    # 3) 展示信息
    km_path = os.path.join(INDEX_DIR, "kuan_meta.json")
    km = _read_json(km_path, {})
    km[kuan] = {"kuan": kuan, "n_images": 1, "n_colorways": 1, "colorways": ["1"],
                "places": [note or "用户投稿"], "codes": [code],
                "file": code + ".png", "thumb_url": "/v1/thumb/%s.jpg" % kuan,
                "swatch": at.get("swatch", []), "color_names": at.get("colors", []),
                "role": ["0"], "notes": ["用户投稿，待归并"]}
    _write_json(km_path, km)

    # 4) 属性表（自动表也补一条，文本检索才认新款）
    ap = os.path.join(INDEX_DIR, "attributes.json")
    tab = _read_json(ap, {})
    tab[kuan] = at
    _write_json(ap, tab)

    # 5) 记录状态
    rec.update({"status": "approved", "kuan": kuan, "code": code,
                "approved": time.strftime("%Y-%m-%d %H:%M:%S"),
                "tags": list(tags or []), "name": name})
    jp, _ = _paths(pid)
    _write_json(jp, rec)

    from . import engine
    engine.reload()
    return {"ok": True, "kuan": kuan, "code": code,
            "thumb_url": "/v1/thumb/%s.jpg" % kuan,
            "note": "已入库并即时生效（外挂库 data/library_extra + index/extra_templates.npz）"}


def reject(pid: str, reason: str = "") -> dict:
    rec = get(pid)
    if not rec:
        return {"ok": False, "error": "记录不存在: %s" % pid}
    rec.update({"status": "rejected", "rejected": time.strftime("%Y-%m-%d %H:%M:%S"),
                "reason": reason})
    jp, _ = _paths(pid)
    _write_json(jp, rec)
    return {"ok": True, "id": pid, "status": "rejected"}


# ---------------------------------------------------------------- 外挂库查询

def extra_lib_dir(kuan: str) -> str:
    return os.path.join(EXTRA_LIB, "款" + kuan)


def stats() -> dict:
    return {"pending": len(list_pending("pending")),
            "approved": len(list_pending("approved")),
            "rejected": len(list_pending("rejected")),
            "extra_templates": (int(np.load(EXTRA_NPZ, allow_pickle=True)["T"].shape[0])
                                if os.path.isfile(EXTRA_NPZ) else 0)}
