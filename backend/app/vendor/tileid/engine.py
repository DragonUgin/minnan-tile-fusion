# -*- coding: utf-8 -*-
"""识别层对外引擎：一张图 → 款 / 配色 / 置信 / 理由。

对外只暴露两个函数：
    identify_image(src, top_k=5) -> dict
    search_text(query, top_k=5)  -> dict
REST / MCP 都只调这两个，换传输层不影响算法。
"""
from __future__ import annotations

import json
import os

import numpy as np
from PIL import Image

from .core import (StructureIndex, Hit, S, _resize_fp, compare_palette, fingerprint,
                   load_image, parse_code, square_crop)
from . import normalize as NZ

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX_DIR = os.environ.get("TILEID_INDEX", os.path.join(HERE, "index"))
def _default_db():
    """优先用新库（登记表版），没有再退回旧库；都没有就返回新库路径（不发库也正常）。"""
    for name in ("花砖库_20261123_2118", "花砖库_编号版_20261119"):
        p = os.path.join(HERE, name)
        if os.path.isdir(p):
            return p
    return os.path.join(HERE, "花砖库_20261123_2118")


DB_ROOT = os.environ.get("TILEID_DB") or _default_db()
THUMB_DIR = os.environ.get("TILEID_THUMBS", os.path.join(HERE, "index", "thumbs"))

# 阈值：来自 _audit/palette_calib.json，改这里就是改行为
T_MATCH = 0.62          # 结构分达到才算"认出来"
T_MARGIN = 0.04         # 与第二名的最小差距
T_NOVEL = 0.42          # 低于此判"库里没有"
T_MATCH_DEGRADED = 0.68  # 质量不足时的"认出来"门槛（更**严**：既然几何没修好，就别装确定）
T_MARGIN_DEGRADED = 0.10
T_NOVEL_DEGRADED = 0.28  # 质量不足时判 novel 的门槛（也更严：宁说候选，不说到没有）
T_DELTA_SAME = 2.5      # 配色视作相同的上限（实测精确率 ~96%）
T_THETA_SAME = 10.0     # 允许的整体色相偏移

# 检索阶段的门槛：只有不自信才往下一段走，干净图止步第一段（0.3 s）
# 门槛不是拍的：实测留一法第一段 n=48，**领先（margin）才是有效信号**，
# 绝对分数不是（p50 只有 0.54）。按"领先≥0.12"放行 79% 的查询，
# 被放行者准确率 94.7%；剩下 21% 才付第二、三段的钱。
T_FAST_MARGIN = 0.12
T_FAST_MIN_SCORE = 0.35
T_SCALE_SCORE = 0.52

# 第四段：参考图内部滑窗（治"查询只是参考里的一块/一个放大局部"）
# 触发条件与预算都写死在这里，改行为改这几个就行。
T_REFINE_BELOW = 0.50      # 前几段最高分低于此值才做精修
REFINE_TOP = 3             # 只对前 3 个款做精修
REFINE_FRACS = (0.45, 0.55, 0.65, 0.75, 0.85)
REFINE_GRID = 3            # 每个比例 3×3 个位置
REFINE_SCALES = (0.90, 1.00, 1.10)

SCALES_FAST = (1.0,)
SCALES_FULL = (0.70, 0.78, 0.88, 1.00, 1.12)

_idx = None
_ref_cache = {}
_REF_CACHE_MAX = 512


def reload():
    """索引/属性变了以后重新加载（审批入库后要用）。"""
    global _idx, _ATTRS, _KUAN_META
    _idx = None
    _ATTRS = None
    _KUAN_META = None
    _ref_cache.clear()




def index() -> StructureIndex:
    global _idx
    if _idx is None:
        _idx = StructureIndex.load(INDEX_DIR)
    return _idx


def index_meta() -> dict:
    try:
        with open(os.path.join(INDEX_DIR, "meta.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {"version": "unknown"}


def _dbpath(rel_or_name: str, pattern_id: str = "") -> str:
    """把记录里的相对路径解析成绝对路径（两种库结构都支持）。"""
    from .core import img_path
    return img_path(DB_ROOT, rel_or_name, ("%s-1-000-00-0" % pattern_id) if pattern_id else "")


def _ref_image(hit) -> Image.Image:
    """取参考图做配色比对。

    **优先读缩略图**（`index/thumbs/`，本来就要随包发），读不到才回落到库原图。
    原因：交付清单里不包含 187.6 MB 的库原图（授权 + 体积），而配色比对原来
    直接读库原图——一旦不发库，`identify_image` 会在进 top3 时抛
    `FileNotFoundError`，不是降级而是崩。实测缩略图（320px）与库原图的配色
    距离差 ≤0.5，判定不变。
    """
    key = hit.file
    if key in _ref_cache:
        return _ref_cache[key]
    base = os.path.basename(hit.file)
    stem = os.path.splitext(base)[0]
    cands = [os.path.join(THUMB_DIR, stem + ".jpg"),
             os.path.join(THUMB_DIR, base),
             _dbpath(hit.file, hit.pattern_id),
             os.path.join(HERE, "data", "library_extra", "款" + hit.pattern_id, base)]
    im = None
    for p in cands:
        if os.path.isfile(p):
            try:
                im = load_image(p)
                break
            except Exception:
                continue
    if im is None:
        raise FileNotFoundError(
            "参考图缺失：既没有 %s，也没有 %s。发包时必须带上 index/thumbs/。"
            % (cands[0], cands[1]))
    if len(_ref_cache) >= _REF_CACHE_MAX:      # 无界缓存会让长跑进程涨内存
        _ref_cache.clear()
    _ref_cache[key] = im
    return im


def quality(im: Image.Image) -> dict:
    g = np.asarray(square_crop(im).convert("L").resize((256, 256), Image.BILINEAR), np.float32) / 255.0
    lap = (-4 * g[1:-1, 1:-1] + g[:-2, 1:-1] + g[2:, 1:-1] + g[1:-1, :-2] + g[1:-1, 2:])
    blur = float(lap.var() * 1e4)
    w, h = im.size
    return {"blur": round(blur, 2), "min_side": min(w, h), "ratio": round(w / h, 3),
            "degraded": bool(blur < 0.8 or min(w, h) < 400)}


def colorway_count(pattern_id: str) -> int:
    """这一款在库里一共有几个配色。"""
    if "_cw" not in _ref_cache:
        from .core import parse_code as _pc
        cnt = {}
        for f in index().files:
            m = _pc(os.path.splitext(f)[0])
            if not m:
                continue
            cnt.setdefault(m["pattern"], set()).add(m["color"])
        _ref_cache["_cw"] = {k: len(v) for k, v in cnt.items()}
    return _ref_cache["_cw"].get(pattern_id, 1)


def _color_status(pal: dict, pattern_id: str):
    """只给两种结论：same（高置信）或 uncertain。

    实测：把 delta/theta 卡紧到 2.5/10，判"同色"的精确率 96%，但只覆盖约 37% 的同色对；
    放宽就会出现大量把"同色"判成"异色"的假阳性（精确率掉到 25%）。
    配色这件事在这批数据上只能高精度、低召回——所以宁可说"待确认"，也不说"不是"。
    """
    if colorway_count(pattern_id) <= 1:
        return "single"                      # 库里就一个配色，没有歧义
    d, th = pal["delta"], abs(pal["theta"])
    if d <= T_DELTA_SAME and th <= T_THETA_SAME:
        return "same"
    return "uncertain"


def _search_staged(im: Image.Image, block=None, exclude=None, topn: int = 24):
    """三段式检索：干净图只付第一段的钱，坏输入才逐级加码。

    第一段：原样 + 切框 两个几何假设，单尺度       ~0.3 s
    第二段：再加 7 档尺度（含 0.70/0.78，专治"查询是参考的局部"）  ~1.0 s
    第三段：再加局部窗口与 ±4° 角度假设（只给前两段都不自信的图）  ~1.5 s

    为什么要多假设：见 `core.search_multi` 与 `normalize.deskew` 的说明。
    几何归一化在识别层只能"猜"，猜错会永久性丢分；把它降级成假设枚举，
    代价是多算几遍，收益是任何一次误判都不会把正确答案挤出去。
    """
    fast_vs = NZ.variants(im, trim=True, square=True)
    fps_fast = [fingerprint(v) for _, v in fast_vs]
    hits = index().search_multi(fps_fast, topn, scales=SCALES_FAST, block=block, exclude=exclude)
    stage = "fast"
    if hits:
        m = hits[0].score - (hits[1].score if len(hits) > 1 else 0.0)
        if m >= T_FAST_MARGIN and hits[0].score >= T_FAST_MIN_SCORE:
            return hits, stage

    hits = index().search_multi(fps_fast, topn, scales=SCALES_FULL, block=block, exclude=exclude)
    stage = "scale"
    if hits and hits[0].score >= T_SCALE_SCORE:
        return hits, stage

    slow_vs = NZ.variants(im, trim=True, square=True,
                          angles=(-4.0, 0.0, 4.0), windows=NZ.window_boxes(0.74))
    fps_slow = [fingerprint(v) for _, v in slow_vs]
    hits2 = index().search_multi(fps_slow, topn, scales=SCALES_FAST, block=block, exclude=exclude)
    merged = {h.pattern_id: h for h in hits}
    for h in hits2:
        cur = merged.get(h.pattern_id)
        if cur is None or h.score > cur.score:
            merged[h.pattern_id] = h
    hits = sorted(merged.values(), key=lambda x: -x.score)

    # 第四段：参考图内部滑窗。前几段只能"缩放+补边"查询，
    # 表达不了"查询是参考图中间那一块"（实测这种情形最高只有 0.17）。
    if hits and hits[0].score < T_REFINE_BELOW:
        hits = _refine_in_reference(im, hits, exclude=exclude)
        stage = "refine"
    return hits, stage


def _refine_in_reference(im: Image.Image, hits, exclude=None):
    """在**参考图内部**按多个比例、多个位置开窗，与查询比，取最大。

    为什么需要它：`_resize_fp` 只能缩放查询本身（缩小时补边），
    而"用户只拍到砖的中间一块"要求的是**在参考图上裁一块**再比。
    两者不等价——补边会造出参考里不存在的假内容。

    实测（`docs/技术说明_v0.2_对接用.md`）：款046 的参考对同一张查询
    0.171 → **0.646**（跨过 match 线）；款003 0.354 → 0.455。
    """
    idx = index()
    pats = [h.pattern_id for h in hits[:REFINE_TOP]]
    fps = [fingerprint(v) for _, v in NZ.variants(im)]

    # 每一款用它自己的所有参考图开窗
    files_by_pat: dict[str, list[str]] = {}
    for f, p in zip(idx.files, idx.patterns):
        if p in pats:
            files_by_pat.setdefault(p, []).append(f)

    best: dict[str, float] = {}
    for p in pats:
        top = 0.0
        for f in files_by_pat.get(p, [])[:2]:
            if exclude and f in exclude:
                continue
            try:
                ref = _ref_image_by_name(p, f)
            except Exception:
                continue
            w, h = ref.size
            for frac in REFINE_FRACS:
                cw, ch = int(w * frac), int(h * frac)
                if cw < 32 or ch < 32:
                    continue
                for y in np.linspace(0, h - ch, REFINE_GRID).astype(int):
                    for x in np.linspace(0, w - cw, REFINE_GRID).astype(int):
                        sub = ref.crop((int(x), int(y), int(x + cw), int(y + ch)))
                        fr = fingerprint(sub)
                        Fr = [np.fft.rfft2(np.rot90(fr, k)) for k in range(4)]
                        for fq in fps:
                            for sc in REFINE_SCALES:
                                Fq = np.fft.rfft2(_resize_fp(fq, sc))
                                for F in Fr:
                                    v = float(np.fft.irfft2(Fq * np.conj(F), s=(S, S)).max())
                                    if v > top:
                                        top = v
        if top > 0:
            best[p] = top

    out = []
    seen = set()
    for h in hits:
        if h.pattern_id in best and best[h.pattern_id] > h.score:
            h = Hit(h.pattern_id, best[h.pattern_id], h.file, h.k, h.scale, h.shift)
        out.append(h)
        seen.add(h.pattern_id)
    out.sort(key=lambda x: -x.score)
    return out


def _ref_image_by_name(pattern_id: str, fname: str) -> Image.Image:
    """按文件名取参考图（优先缩略图，回落库原图），带缓存。"""
    key = fname
    if key in _ref_cache:
        return _ref_cache[key]
    base = os.path.basename(fname)
    stem = os.path.splitext(base)[0]
    cands = [os.path.join(THUMB_DIR, stem + ".jpg"),
             os.path.join(THUMB_DIR, base),
             _dbpath(fname, pattern_id),
             os.path.join(HERE, "data", "library_extra", "款" + pattern_id, base)]
    for p in cands:
        if os.path.isfile(p):
            im = load_image(p)
            if len(_ref_cache) >= _REF_CACHE_MAX:
                _ref_cache.clear()
            _ref_cache[key] = im
            return im
    raise FileNotFoundError(fname)


def decide(structure: float, margin: float, degraded: bool) -> str:
    """三态决策（抽出来单独可测，评测脚本与线上走同一条路径）。

    质量不足时**不允许轻易说"库里没有"**：实测干净图就有 17.7% 的
    "库里明明有"被判 novel，退化输入升到 75–92%。对采集工具，
    把已有的砖误报成新款是最贵的错误（会让人去重复采集）。
    """
    if degraded:
        if structure < T_NOVEL_DEGRADED:
            return "novel"
        if structure >= T_MATCH_DEGRADED and margin >= T_MARGIN_DEGRADED:
            return "match"
        return "candidate"
    if structure < T_NOVEL:
        return "novel"
    if structure >= T_MATCH and margin >= T_MARGIN:
        return "match"
    return "candidate"


def identify_image(src, top_k: int = 5) -> dict:
    im = load_image(src)
    q = quality(im)
    hits, stage = _search_staged(im)

    best = {}
    for h in hits:
        cur = best.get(h.pattern_id)
        if cur is None or h.score > cur.score:
            best[h.pattern_id] = h
    ordered = sorted(best.values(), key=lambda x: -x.score)[:top_k]

    # 配色比对用**归一化后**的图：对齐结果（旋转/尺度/平移）是对归一化坐标算的，
    # 拿原图去比会把对齐作废。
    q_norm, _norm_info = NZ.preprocess(im)

    out = []
    for rank, h in enumerate(ordered):
        meta = parse_code(os.path.splitext(h.file)[0]) or {}
        item = {"pattern_id": h.pattern_id, "structure": round(h.score, 3),
                "color_id": meta.get("color", "?"), "role": meta.get("role", "0"),
                "file": h.file, "thumb_url": f"/v1/thumb/{h.pattern_id}.jpg", "hit": h}
        if rank < 3 and h.score >= T_NOVEL * 0.7:
            pal = compare_palette(_ref_image(h), h, q_norm)
            item["palette"] = pal
            item["color_status"] = _color_status(pal, h.pattern_id)
        else:
            item["palette"] = None
            item["color_status"] = "unknown"
        out.append(item)

    if not out:
        return {"ok": False, "error": "index empty"}

    top1 = out[0]
    margin = top1["structure"] - (out[1]["structure"] if len(out) > 1 else 0.0)
    decision = decide(top1["structure"], margin, q["degraded"])

    reason = _reason(decision, top1, margin, q)
    cands = [{k: v for k, v in c.items() if k != "hit"} for c in out]
    return {
        "ok": True,
        "index_version": index_meta().get("version", "unknown"),
        "decision": decision,
        "pattern": {"id": top1["pattern_id"], "structure": top1["structure"],
                    "margin": round(margin, 3)},
        "color": top1["palette"] and {"id": top1["color_id"], "status": top1["color_status"],
                                      "colorways_in_db": colorway_count(top1["pattern_id"]),
                                      **top1["palette"]},
        "candidates": cands,
        "quality": q,
        "search_stage": stage,
        "reason": reason,
        # 展示用：款的信息 + 素材图地址（MCP/Agent 可直接渲染）
        "display": _display(top1["pattern_id"], top1["color_id"]),
    }


def _display(pattern_id: str, color_id: str = "?") -> dict:
    km = kuan_meta(pattern_id)
    n_cw = km.get("n_colorways") or colorway_count(pattern_id)
    title = f"{pattern_id} 号款"
    if n_cw and int(n_cw) > 1:
        title += f"（{n_cw} 个配色）"
    return {
        "kuan": pattern_id,
        "title": title,
        "subtitle": ("、".join(km.get("places") or []) or "库内藏品"),
        "thumb_url": f"/v1/thumb/{pattern_id}.jpg",
        "swatch": km.get("swatch") or [],
        "color_names": km.get("color_names") or [],
        "n_images": km.get("n_images"),
        "n_colorways": n_cw,
        "codes": (km.get("codes") or [])[:6],
        "color_id": color_id,
        "rights": km.get("rights") or [],
        "public_ok": bool(km.get("public_ok")),
    }



def _reason(decision, top1, margin, q) -> str:
    s = top1["structure"]
    warn = ""
    if q.get("degraded"):
        bits = []
        if q.get("min_side", 999) < 400:
            bits.append("分辨率偏低（短边 %d）" % q["min_side"])
        if q.get("blur", 9) < 0.8:
            bits.append("画面偏糊")
        warn = "图片质量%s，结论仅供参考。" % ("、".join(bits) if bits else "不足")

    if decision == "novel":
        return (f"最接近的一款结构分只有 {s:.2f}，低于库里已有款的水平，"
                f"可能是库中还没有的新款。{warn}")
    if decision == "match":
        if top1["color_status"] == "single":
            base = (f"与 {top1['pattern_id']} 号款结构吻合（{s:.2f}，领先第二名 {margin:.2f}）。"
                    f"这款库里只有一个配色。")
        elif top1["color_status"] == "same":
            base = f"与 {top1['pattern_id']} 号款结构吻合（{s:.2f}），配色也对得上。"
        else:
            base = (f"结构上是 {top1['pattern_id']} 号款（{s:.2f}），"
                    f"但这款在库里有多个配色，照片颜色受光线影响，配色需要对照参考图确认。")
        return base + warn
    return (f"最像 {top1['pattern_id']} 号款（{s:.2f}），但和第二名差距只有 {margin:.2f}，"
            f"建议人工确认。{warn}")



# ---------------------------------------------------------------- 文本检索

_LEXICON_CACHE = {}


def _load_attrs():
    if "attrs" in _LEXICON_CACHE:
        return _LEXICON_CACHE["attrs"]
    path = os.path.join(HERE, "data", "attributes.json")
    data = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    _LEXICON_CACHE["attrs"] = data
    return data


# 极简同义词表：先把人话压到属性词，再查表
SYNONYMS = {
    "玫瑰": ["蔷薇", "团花", "花"], "月季": ["蔷薇", "团花", "花"], "蔷薇": ["团花", "花"],
    "牡丹": ["牡丹", "团花", "花"], "菊": ["菊", "放射", "花"], "莲": ["莲", "花"],
    "荷": ["莲", "花"], "象": ["象", "动物"], "大象": ["象", "动物"],
    "凤凰": ["凤", "鸟", "动物"], "鸟": ["鸟", "动物"], "孔雀": ["孔雀", "鸟", "动物"],
    "鱼": ["鱼", "动物"], "蝴蝶": ["蝶", "动物"], "蝙蝠": ["蝠", "动物"],
    "鹿": ["鹿", "动物"], "狮子": ["狮", "动物"], "兔": ["兔", "动物"],
    "几何": ["几何"], "回纹": ["回纹", "几何"], "菱": ["菱形", "几何"],
    "八角": ["八角", "几何"], "方格": ["方格", "几何"], "条纹": ["条纹", "几何"],
    "卷草": ["卷草"], "缠枝": ["缠枝"], "花": ["花"], "叶": ["叶"],
    "蓝": ["蓝"], "绿": ["绿"], "红": ["红"], "粉": ["粉"], "黄": ["黄"], "白": ["白"],
}


_ATTRS = None


def attribute_table():
    """自动属性表（颜色/构图/边框/对称/繁复）+ 人工补标（可选）。"""
    global _ATTRS
    if _ATTRS is None:
        from . import attrs as A
        _ATTRS = (A.load(INDEX_DIR), A.load_extra(HERE))
    return _ATTRS


def _text_scores(query: str) -> dict:
    """文字通道：款号 -> 分数(0..1)。"""
    if not (query or "").strip():
        return {}
    from . import attrs as A
    table, extra = attribute_table()
    r = A.search(query, table, extra, top_k=10000)
    return {x["pattern_id"]: float(x["score"]) for x in r.get("results", [])}


def _image_scores(src, block=None, topn: int = 24) -> tuple[dict, dict]:
    """图片通道：款号 -> 结构分(0..1)，外加 identify 需要的旁路信息。"""
    im = load_image(src)
    q = quality(im)
    hits, stage = _search_staged(im, block=block, topn=topn)
    best = {}
    for h in hits:
        cur = best.get(h.pattern_id)
        if cur is None or h.score > cur.score:
            best[h.pattern_id] = h
    return {k: float(v.score) for k, v in best.items()}, {"quality": q, "stage": stage, "hits": best}


def search_fused(image=None, text: str = "", top_k: int = 5,
                 w_image: float = 0.70, w_text: float = 0.30) -> dict:
    """图文融合检索：图片为主、文字为辅，两者都可为空。

    · 只给图   → 等同 identify（结构分排序）
    · 只给文字 → 等同 search_text（属性分排序）
    · 都给     → fused = w_img·结构分 + w_txt·文字分（缺失通道时权重自动归一）

    为什么要融合而不是"文字先过滤再比图"：文字描述常常只覆盖一部分
    （"蓝白的"说不出款式），硬过滤会把正确款直接筛掉；加权融合则保留图片的主判权，
    文字只在图片分接近时起作用。
    """
    has_img = image is not None
    has_txt = bool((text or "").strip())
    if not has_img and not has_txt:
        return {"ok": False, "error": "image 与 text 至少要给一个"}

    img_s, info = ({}, {})
    if has_img:
        img_s, info = _image_scores(image, topn=60 if has_txt else 24)
    txt_s = _text_scores(text) if has_txt else {}

    wi = w_image if has_img else 0.0
    wt = w_text if has_txt else 0.0
    tot = wi + wt
    if tot <= 0:
        return {"ok": False, "error": "权重无效"}
    wi, wt = wi / tot, wt / tot

    pats = set(img_s) | set(txt_s)
    rows = []
    for p in pats:
        si = img_s.get(p, 0.0)
        st = txt_s.get(p, 0.0)
        fused = wi * si + wt * st
        rows.append({"pattern_id": p, "structure": round(si, 3),
                     "text_score": round(st, 3), "score": round(fused, 3)})
    rows.sort(key=lambda x: (-x["score"], x["pattern_id"]))
    rows = rows[:top_k]

    for r in rows:
        km = kuan_meta(r["pattern_id"])
        r["thumb_url"] = "/v1/thumb/%s.jpg" % r["pattern_id"]
        r["name"] = km.get("kuan") and (km.get("name") or "")
        r["colors"] = km.get("color_names") or []

    top = rows[0] if rows else None
    margin = (rows[0]["score"] - rows[1]["score"]) if len(rows) > 1 else (rows[0]["score"] if rows else 0)
    if has_img and top:
        decision = decide(top["structure"], top["structure"] - (rows[1]["structure"] if len(rows) > 1 else 0),
                          (info.get("quality") or {}).get("degraded", False))
    else:
        decision = "candidate" if top and top["score"] > 0 else "novel"

    return {
        "ok": True,
        "mode": "image+text" if has_img and has_txt else ("image" if has_img else "text"),
        "weights": {"image": round(wi, 2), "text": round(wt, 2)},
        "decision": decision,
        "pattern": {"id": top["pattern_id"]} if top else None,
        "results": rows,
        "display": _display(top["pattern_id"], "?") if top else None,
        "quality": (info.get("quality") or None),
        "search_stage": (info.get("stage") or None),
        "text_terms": None,
    }


def search_text(query: str, top_k: int = 5) -> dict:
    """一句话找砖。自动信号（颜色/构图/边框/对称/繁复）无需人工；
    题材语义（玫瑰/大象）需要 `data/attributes_extra.json` 人工补标，
    没标时会在 `unanswerable_terms` 里如实返回，让上层别硬编。"""
    from . import attrs as A
    table, extra = attribute_table()
    return A.search(query, table, extra, top_k)


def kuan_meta(pattern_id: str) -> dict:
    """款的展示信息（张数/配色/地点/色卡/代表图）。"""
    global _KUAN_META
    try:
        if _KUAN_META is None:
            p = os.path.join(INDEX_DIR, "kuan_meta.json")
            _KUAN_META = json.load(open(p, encoding="utf-8")) if os.path.isfile(p) else {}
    except Exception:
        _KUAN_META = {}
    return (_KUAN_META or {}).get(pattern_id, {})


_KUAN_META = None
