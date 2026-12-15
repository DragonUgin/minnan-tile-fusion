# -*- coding: utf-8 -*-
"""属性层：把"用户说的一句话"映射到库里的款。

分两类信号，权重不同：

  **自动可算**（本模块负责，无需人工）
    颜色   主色 2 个 + 色系（冷/暖/中性）        ← 调色板
    曲直   直线能量占比（几何/回纹 ↔ 花卉/卷草）  ← 梯度方向直方图
    对称   单纹 / 二方 / 四方 / 四方带镜像        ← 结构指纹自相关
    繁复   结构密度分位（素净 ↔ 繁复）            ← 高通能量
    边框   有没有一圈边饰                        ← 边框检测
    构图   中心为主 / 满铺                        ← 中心与边缘能量比

  **必须人工**（`data/attributes_extra.json`，15 分钟能标完常用的十几个款）
    题材   玫瑰 / 牡丹 / 象 / 凤 / 鱼 …           ← 语义，图像算不出来
    雅名   “缠枝牡丹”这类叫法

设计原则：**没有人工标注也要能用**——自动信号先给出候选，并把
"哪些词我答不了"明确回给上层，让大模型如实说"题材还没标"，而不是硬编。
"""
from __future__ import annotations

import json
import math
import os

import numpy as np
from PIL import Image

from .core import load_image, fingerprint, code_dir, list_db_lines, parse_code, S

# ---------------------------------------------------------------- 词表

COLOR_WORDS = {
    "白": ["白", "奶白", "米白", "雪白"], "米": ["米", "米黄", "杏", "卡其"],
    "灰": ["灰", "青灰", "烟灰"], "黑": ["黑", "墨"],
    "黄": ["黄", "姜黄", "土黄", "金", "赭"],
    "橙": ["橙", "橘", "陶", "砖红"],
    "红": ["红", "绛", "朱", "枣红", "玫红"],
    "粉": ["粉", "桃", "藕"],
    "绿": ["绿", "青绿", "墨绿", "草绿", "豆绿", "孔雀绿"],
    "青": ["青", "天青", "湖蓝", "青花"],
    "蓝": ["蓝", "宝蓝", "藏蓝", "钴蓝"],
    "紫": ["紫", "酱", "藕荷"],
}

# 用户会说、但算法算不出来的（题材语义）——不是"忽略了"，而是显式告知
SEMANTIC_WORDS = {
    "玫瑰": ["玫瑰", "月季", "蔷薇"], "牡丹": ["牡丹"], "菊": ["菊", "菊花"],
    "莲": ["莲", "荷", "荷花"], "梅": ["梅", "梅花"], "兰": ["兰"],
    "象": ["象", "大象"], "凤": ["凤", "凤凰"], "鸟": ["鸟", "孔雀", "鹤", "燕"],
    "鱼": ["鱼"], "蝶": ["蝶", "蝴蝶"], "鹿": ["鹿"], "狮": ["狮", "狮子"],
    "龙": ["龙"], "蝙蝠": ["蝠", "蝙蝠"],
}

GEOMETRIC_WORDS = {
    "几何": ["几何", "纯几何", "格子"],
    "花卉": ["花卉", "花纹", "花"],
}

LAYOUT_WORDS = {
    "对称": ["对称", "规整", "端庄"],
    "满铺": ["满铺", "连续", "四方", "密"],
    "中心": ["居中", "中心", "圆"],
    "边框": ["边框", "有边", "带边", "带框", "有框", "圈边", "包边", "边饰"],
    "素净": ["素", "简单", "简洁", "清淡"],
    "繁复": ["繁复", "复杂", "花哨", "密"],
}

COMPLEX_TERMS = 0.0

def color_name(hexstr: str) -> str:
    """hex → 中文色名（粗分类，够检索用）。"""
    try:
        h = hexstr.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except Exception:
        return "?"
    mx, mn = max(r, g, b), min(r, g, b)
    v, s = mx, (0 if mx == 0 else (mx - mn) / mx)
    if v < 0.28:
        return "黑"
    if s < 0.12:
        return "白" if v > 0.80 else "灰"
    # hue
    if mx == r:
        hdeg = 60 * ((g - b) / (mx - mn) % 6)
    elif mx == g:
        hdeg = 60 * ((b - r) / (mx - mn) + 2)
    else:
        hdeg = 60 * ((r - g) / (mx - mn) + 4)
    if s < 0.22 and v > 0.72 and 25 <= hdeg <= 65:
        return "米"
    if hdeg < 16 or hdeg >= 345:
        return "红"
    if hdeg < 42:
        return "橙"
    if hdeg < 70:
        return "黄"
    if hdeg < 160:
        return "绿"
    if hdeg < 200:
        return "青"
    if hdeg < 250:
        return "蓝"
    if hdeg < 290:
        return "紫"
    return "粉"


def palette_of_image(im, k: int = 5):
    """取一张图的代表性色卡（hex 列表，按面积从大到小）。"""
    from .core import palette_of, rgb_to_lab, square_crop, COLOR_SIZE
    im2 = square_crop(im).resize((COLOR_SIZE, COLOR_SIZE), Image.LANCZOS)
    rgb = np.asarray(im2, np.float32)
    C, labels = palette_of(rgb_to_lab(rgb), k)
    areas = np.bincount(labels.ravel(), minlength=len(C))
    order = np.argsort(-areas)
    # 反解 Lab → 近似 RGB（Lab 是线性的粗略值，直接用聚类后像素均值更准）
    out = []
    flat = rgb.reshape(-1, 3)
    for j in order:
        m = labels.ravel() == j
        if m.sum() == 0:
            continue
        c = flat[m].mean(0)
        out.append("#%02x%02x%02x" % tuple(int(max(0, min(255, round(x)))) for x in c))
    return out


# 题材词 → 视觉代理：题材本身算不出来，但可以退一步用"常见配色 + 花卉/几何倾向"给近似候选。
# 注意：这只是"像"，不是"就是"。返回时会在 note 里明确说明。
MOTIF_PROXY = {
    "玫瑰": {"colors": ["红", "粉"], "geo": ["花卉"]},
    "牡丹": {"colors": ["红", "粉"], "geo": ["花卉"]},
    "菊": {"colors": ["黄", "白"], "geo": ["花卉"]},
    "莲": {"colors": ["粉", "白"], "geo": ["花卉"]},
    "梅": {"colors": ["红", "白"], "geo": ["花卉"]},
    "兰": {"colors": ["绿", "白"], "geo": ["花卉"]},
    "象": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "凤": {"colors": ["红", "黄"], "geo": ["花卉"]},
    "鸟": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "鱼": {"colors": [], "geo": ["花卉"], "layout": ["满铺"]},
    "蝶": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "鹿": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "狮": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "龙": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
    "蝙蝠": {"colors": [], "geo": ["花卉"], "layout": ["繁复"]},
}


# 抽象说法 → 标签（这些词本身不是题材，但用户会说）
EXTRA_WORDS = {
    "具象": ["象形", "具象", "写实", "有人物", "有动物", "动物", "人物"],
    "抽象": ["抽象", "纯几何", "线条"],
    "暖": ["暖色", "暖调", "偏暖"],
    "冷": ["冷色", "冷调", "偏冷"],
}


# ---------------------------------------------------------------- 特征


def _symmetry(fp: np.ndarray) -> tuple[str, dict]:
    """结构指纹的自相关：判断对称群。"""
    def corr(a, b):
        A = np.fft.rfft2(a); B = np.fft.rfft2(b)
        return float(np.fft.irfft2(A * np.conj(B), s=(S, S)).max())
    r180 = corr(fp, np.rot90(fp, 2))
    r90 = corr(fp, np.rot90(fp, 1))
    fh = corr(fp, np.fliplr(fp))
    fv = corr(fp, np.flipud(fp))
    g = "p1"
    if r180 > 0.80:
        g = "p2"
    if r90 > 0.80:
        g = "p4"
        if max(fh, fv) > 0.80:
            g = "p4m"
    if g == "p1" and max(fh, fv) > 0.82:
        g = "pm"
    return g, {"r180": round(r180, 3), "r90": round(r90, 3),
               "flipH": round(fh, 3), "flipV": round(fv, 3)}


def _orient_entropy(im) -> float:
    """方向熵：方向越集中越小（偏几何/线条），越分散越大（偏花卉/曲线）。

    ⚠️ 这是**弱信号**。实测在 141 款里：三角/菱形 0.73、回纹 0.90、玫瑰 0.94–0.97、
    卷草 0.98——能分出"极端几何"和"极端花卉"，中间段重叠严重。
    所以它只用来给候选**微调**排序，不用来断言"这是几何纹/花卉纹"。
    """
    from .normalize import _highpass, _orient_hist
    h = _orient_hist(_highpass(im, 192, div=8), bins=180).astype(np.float64)
    p = h / (h.sum() + 1e-12)
    p = p[p > 0]
    return float(-(p * np.log(p)).sum() / np.log(180))


def _energy(im, size=96) -> float:
    from .normalize import _highpass
    hp = _highpass(im, size, div=8)
    return float(np.abs(hp).mean())


def _center_edge(im, size=96) -> float:
    """中心能量 / 边缘能量。>1 表示"中心团花"，≈1 表示满铺。"""
    from .normalize import _highpass
    hp = np.abs(_highpass(im, size, div=8))
    m = size // 4
    c = hp[m:size - m, m:size - m].mean()
    e = (hp.sum() - hp[m:size - m, m:size - m].sum()) / (hp.size - (size - 2 * m) ** 2)
    return float(c / (e + 1e-9))


def _lumant_family(swatches) -> str:
    """从 hex 色卡判断冷暖：按 a*/b* 的平均方向。"""
    if not swatches:
        return "中性"
    a_sum = b_sum = 0.0
    for h in swatches[:4]:
        try:
            h = h.lstrip("#")
            r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
        except Exception:
            continue
        # 粗略 Lab 的 a*/b* 方向：a = 红绿轴，b = 黄蓝轴
        a_sum += (r - g) * 0.6 + (r - b) * 0.4
        b_sum += (r + g) * 0.5 - b
    if abs(a_sum) < 30 and abs(b_sum) < 30:
        return "中性"
    if b_sum > 30:
        return "暖"
    if a_sum > 30:
        return "暖"
    return "冷"


def extract(im, swatches=None) -> dict:
    """单张参考图的自动属性。"""
    from .normalize import detect_frame
    fp = fingerprint(im)
    g, sym = _symmetry(fp)
    frame = max(detect_frame(im))
    return {
        "sym": g,
        "sym_scores": sym,
        "entropy": round(_orient_entropy(im), 3),
        "energy": round(_energy(im), 4),
        "center_edge": round(_center_edge(im), 3),
        "border": bool(frame > 0.035),
        "border_pct": round(frame, 3),
        "family": _lumant_family(swatches or []),
    }


# ---------------------------------------------------------------- 建表


def build(root: str, out_path: str | None = None, auto_json: str | None = None,
          kuans=None) -> dict:
    """对库里每款抽属性。每款取一张**基准图**（没有基准图就用该款第一张）。

    两种库结构都支持（见 dbadapter）：旧库按 款XXX/ 目录，新库按 档号登记表.csv。
    颜色不再依赖外部 `attributes.auto.json`，直接从图里取色卡算，
    这样新库（没有 auto.json）也能一次建好。
    """
    from .dbadapter import open_db
    from .core import img_path
    db = open_db(root)
    per_kuan: dict[str, dict] = {}
    for r in db.bases():
        if kuans is not None and r["kuan"] not in kuans:
            continue                            # public-only 时跳过不可公开的款
        cur = per_kuan.get(r["kuan"])
        # 优先用"自采/可公开"的图（对外更稳），否则保留先到的
        if cur is None or (r.get("source") == "自采" and cur.get("source") != "自采"):
            per_kuan[r["kuan"]] = r
    table = {}
    energies = []
    for pat, rec in per_kuan.items():
        try:
            im = load_image(img_path(root, rec["file"], rec["code"]))
        except Exception:
            continue
        sw = []
        try:
            sw = palette_of_image(im, 5)
        except Exception:
            pass
        a = extract(im, sw)
        a["file"] = rec["file"]
        a["code"] = rec["code"]
        a["n_images"] = sum(1 for x in db.records() if x["kuan"] == pat)
        a["n_colorways"] = len({x["color"] for x in db.records() if x["kuan"] == pat})
        a["swatch"] = sw
        a["colors"] = list(dict.fromkeys(color_name(x) for x in sw))[:2]
        table[pat] = a
        energies.append((pat, a["energy"]))
    energies.sort(key=lambda x: x[1])
    n = max(1, len(energies))
    for rank, (pat, _e) in enumerate(energies):
        table[pat]["complexity"] = round(rank / (n - 1) if n > 1 else 0.5, 3)
    if out_path:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        json.dump(table, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return table


def load(index_dir: str) -> dict:
    p = os.path.join(index_dir, "attributes.json")
    if os.path.isfile(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def load_extra(here: str) -> dict:
    """人工补标（可选）。格式：{"003": {"tags":["玫瑰","花卉"], "name":"缠枝玫瑰"}}"""
    p = os.path.join(here, "data", "attributes_extra.json")
    if os.path.isfile(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            return {}
    return {}


# ---------------------------------------------------------------- 检索


def _expand(query: str):
    """把一句话拆成 (颜色集合, 几何倾向, 布局诉求, 题材词, 命中词表)。"""
    q = query or ""
    colors, geo, layout, semantic, hit = set(), [], [], [], []
    for canon, words in COLOR_WORDS.items():
        ws = [w for w in words if w in q]
        if ws:
            colors.add(canon); hit.append(canon); hit.extend(ws)
    for canon, words in GEOMETRIC_WORDS.items():
        ws = [w for w in words if w in q]
        if ws:
            geo.append(canon); hit.append(canon); hit.extend(ws)
    for canon, words in LAYOUT_WORDS.items():
        ws = [w for w in words if w in q]
        if ws:
            layout.append(canon); hit.append(canon); hit.extend(ws)
    for canon, words in SEMANTIC_WORDS.items():
        if any(w in q for w in words):
            semantic.append(canon); hit.append(canon)
    for canon, words in EXTRA_WORDS.items():
        ws = [w for w in words if w in q]
        if ws:
            hit.append(canon); hit.extend(ws)
    return colors, geo, layout, semantic, hit


def save_extra(here: str, kuan: str, tags=None, name=None, note=None) -> dict:
    """把人工标注写进 data/attributes_extra.json（原子写，保留其它款）。

    标注页和"手写 JSON"最终都落到这个文件，所以两种入口不会互相覆盖。
    """
    p = os.path.join(here, "data", "attributes_extra.json")
    data = load_extra(here)
    cur = dict(data.get(kuan) or {})
    if tags is not None:
        cur["tags"] = sorted({str(t).strip() for t in tags if str(t).strip()})
    if name is not None:
        cur["name"] = str(name).strip()
    if note is not None:
        cur["note"] = str(note).strip()
    data[kuan] = cur
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1, sort_keys=True)
    os.replace(tmp, p)
    return cur


def _score(colors, geo, layout, semantic, table, extra, terms=None, raw=""):
    """按给定诉求给每款打分。返回 [(分数, 款号, 理由)]，已排序。"""
    semantic_known = set()
    for pat, e in extra.items():
        for t in (e.get("tags") or []):
            semantic_known.add(t)
    scored = []
    for pat, a in table.items():
        sc = 0.0; w = 0.0; why = []
        if colors:
            cs = set(a.get("colors") or [])
            inter = colors & cs
            if inter:
                sc += 3.0 * len(inter) / len(colors); why.append("配色含" + "".join(sorted(inter)))
            w += 3.0
        tags0 = set((extra.get(pat) or {}).get("tags") or [])
        keys0 = set(terms or []) | set(semantic or [])
        has_tag = bool(tags0 & keys0)
        if geo and not has_tag:
            e = float(a.get("entropy", 0.93))
            w += 0.6
            for g in geo:
                if g == "几何":
                    sc += 0.6 * float(min(max((0.95 - e) / 0.20, 0.0), 1.0))
                else:
                    sc += 0.6 * float(min(max((e - 0.90) / 0.08, 0.0), 1.0))
        for l in layout:
            w += 1.5
            if l == "对称" and a.get("sym") in ("p2", "p4", "p4m", "pm"):
                sc += 1.5; why.append("结构对称(" + a.get("sym", "") + ")")
            if l == "满铺" and float(a.get("center_edge", 1)) < 1.25:
                sc += 1.5; why.append("满铺")
            if l == "中心" and float(a.get("center_edge", 1)) >= 1.25:
                sc += 1.5; why.append("中心团花")
            if l == "边框" and a.get("border"):
                sc += 1.5; why.append("带边饰")
            if l == "素净" and float(a.get("complexity", 0.5)) < 0.4:
                sc += 1.5; why.append("较素净")
            if l == "繁复" and float(a.get("complexity", 0.5)) > 0.6:
                sc += 1.5; why.append("较繁复")
        ex = extra.get(pat) or {}
        tags = set(ex.get("tags") or [])
        # 人工标签对**任何**命中词都加权（不只是题材词）：
        # 这样标了"回纹/卷草"的款，搜"回纹"时能排在只有弱信号猜出来的款前面。
        keys = set(terms or []) | set(semantic or [])
        if keys:
            w += 4.0
            inter = tags & keys
            if inter:
                # 按"查询概念覆盖率"给分：命中 2/3 个概念就是 0.67，避免一个词就顶满
                sc += 4.0 * len(inter) / len(keys)
                why.append("标签:" + "、".join(sorted(inter)))
        if w <= 0 or sc <= 0:
            continue
        scored.append((sc / w, pat, why))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return scored


def search(query: str, table: dict, extra: dict, top_k: int = 5) -> dict:
    """文本 → 候选款。

    题材词（玫瑰/大象）本库未标注时**不返回空**：退一步用"常见配色 + 花卉/几何倾向"
    给近似候选，并在 note 里明确写清"只是像、不是同款"。这样页面不会看起来"搜不到"。
    """
    colors, geo, layout, semantic, hit = _expand(query)
    if not table:
        return {"ok": False, "error": "attribute table not built",
                "hint": "运行 python tools/build_all.py --db <库目录> 生成 index/",
                "results": []}

    semantic_known = set()
    for pat, e in extra.items():
        for t in (e.get("tags") or []):
            semantic_known.add(t)
    answerable_sem = [t for t in semantic if t in semantic_known]
    unanswerable = [t for t in semantic if t not in semantic_known]

    # 标签词直接出现在查询里（如"回纹""卷草"）也算一个查询概念
    all_tags = set()
    for _p, _e in extra.items():
        all_tags |= set((_e.get("tags") or []))
    qterms = set(hit) | {t for t in all_tags if t and t in (query or "")}
    scored = _score(colors, geo, layout, semantic, table, extra, terms=qterms, raw=query)
    fallback = False
    used = {"colors": sorted(colors), "geo": list(geo), "layout": list(layout)}
    if not scored and unanswerable:
        # 题材答不了 → 用代理（常见配色/构图）再算一次
        pc, pg, pl = set(), set(), set()
        for t in unanswerable:
            p = MOTIF_PROXY.get(t) or {}
            pc |= set(p.get("colors") or [])
            pg |= set(p.get("geo") or [])
            pl |= set(p.get("layout") or [])
        if pc or pg or pl:
            scored = _score(pc, pg, pl, [], table, extra, terms=qterms, raw=query)
            fallback = bool(scored)
            used = {"colors": sorted(pc), "geo": sorted(pg), "layout": sorted(pl)}

    results = []
    for sc, pat, why in scored[:top_k]:
        a = table.get(pat, {})
        ex = extra.get(pat) or {}
        results.append({
            "pattern_id": pat,
            "score": round(float(sc), 3),
            "name": ex.get("name") or "",
            "tags": sorted(set((ex.get("tags") or [])) | set(a.get("colors") or [])),
            "swatch": a.get("swatch", []),
            "thumb_url": f"/v1/thumb/{pat}.jpg",
            "reason": "；".join(why[:4]),
        })

    notes = []
    if unanswerable:
        notes.append("本库暂未标注题材（" + "、".join(unanswerable) + "）。")
    if fallback:
        notes.append("以下候选是按 " + "/".join(
            used["colors"] + used["geo"] + used["layout"]) + " 推出来的近似结果，只保证像，不保证是同款。")
    if geo and not fallback:
        notes.append("「" + "、".join(geo) + "」只能按线条疏密弱猜，不保证准。")
    if len(scored) > top_k:
        notes.append("共 %d 款符合，这里给前 %d 个。" % (len(scored), top_k))

    return {
        "ok": True,
        "query": query,
        "terms": sorted(set(hit)),
        "results": results,
        "n_matched": len(scored),
        "unanswerable_terms": unanswerable,
        "weak_terms": list(geo),
        "fallback": fallback,
        "fallback_used": used if fallback else None,
        "note": " ".join(notes),
        "coverage": {"patterns_with_attrs": len(table),
                     "patterns_with_semantic_tags": len(semantic_known)},
    }
