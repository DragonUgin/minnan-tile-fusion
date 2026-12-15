"""文字检索：把一句话映射到库内「款|色」候选。

词表与权重沿用识别层 B 的属性检索经验：颜色 3.0、人工标签 4.0、布局 1.5、
几何 0.6。打分只表示「像不像」，不产出概率、不宣称准确率；未标注的题材词
会明确回传给上层，并退一步用常见配色/构图给近似候选，而不是返回空结果。
"""
from __future__ import annotations

from typing import Any

COLOR_WORDS: dict[str, list[str]] = {
    "白": ["白", "奶白", "米白", "雪白"],
    "米": ["米", "米黄", "杏", "卡其"],
    "灰": ["灰", "青灰", "烟灰"],
    "黑": ["黑", "墨"],
    "黄": ["黄", "姜黄", "土黄", "金", "赭"],
    "橙": ["橙", "橘", "陶", "砖红"],
    "红": ["红", "绛", "朱", "枣红", "玫红"],
    "粉": ["粉", "桃", "藕"],
    "绿": ["绿", "青绿", "墨绿", "草绿", "豆绿", "孔雀绿"],
    "青": ["青", "天青", "湖蓝", "青花"],
    "蓝": ["蓝", "宝蓝", "藏蓝", "钴蓝"],
    "紫": ["紫", "酱", "藕荷"],
}

SEMANTIC_WORDS: dict[str, list[str]] = {
    "玫瑰": ["玫瑰", "月季", "蔷薇"],
    "牡丹": ["牡丹"],
    "菊": ["菊", "菊花"],
    "莲": ["莲", "荷", "荷花"],
    "梅": ["梅", "梅花"],
    "兰": ["兰"],
    "象": ["象", "大象"],
    "凤": ["凤", "凤凰"],
    "鸟": ["鸟", "孔雀", "鹤", "燕"],
    "鱼": ["鱼"],
    "蝶": ["蝶", "蝴蝶"],
    "鹿": ["鹿"],
    "狮": ["狮", "狮子"],
    "龙": ["龙"],
    "蝙蝠": ["蝠", "蝙蝠"],
}

GEOMETRIC_WORDS: dict[str, list[str]] = {
    "几何": ["几何", "纯几何", "格子"],
    "花卉": ["花卉", "花纹", "花"],
}

LAYOUT_WORDS: dict[str, list[str]] = {
    "对称": ["对称", "规整", "端庄"],
    "满铺": ["满铺", "连续", "四方", "密"],
    "中心": ["居中", "中心", "圆"],
    "边框": ["边框", "有边", "带边", "带框", "有框", "圈边", "包边", "边饰"],
    "素净": ["素", "简单", "简洁", "清淡"],
    "繁复": ["繁复", "复杂", "花哨", "密"],
}

EXTRA_WORDS: dict[str, list[str]] = {
    "具象": ["象形", "具象", "写实", "有人物", "有动物", "动物", "人物"],
    "抽象": ["抽象", "纯几何", "线条"],
    "暖": ["暖色", "暖调", "偏暖"],
    "冷": ["冷色", "冷调", "偏冷"],
}

#: 题材本身算不出来，退一步用「常见配色 + 花卉/几何倾向」给近似候选。
#: 返回时会在 note 里说明这是「像」，不是「就是」。
MOTIF_PROXY: dict[str, dict[str, list[str]]] = {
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


def _expand(query: str) -> tuple[set[str], list[str], list[str], list[str], list[str]]:
    """把一句话拆成 (颜色集合, 几何倾向, 布局诉求, 题材词, 命中词表)。"""
    text = query or ""
    colors: set[str] = set()
    geo: list[str] = []
    layout: list[str] = []
    semantic: list[str] = []
    hit: list[str] = []
    for canon, words in COLOR_WORDS.items():
        matched = [word for word in words if word in text]
        if matched:
            colors.add(canon)
            hit.append(canon)
            hit.extend(matched)
    for canon, words in GEOMETRIC_WORDS.items():
        matched = [word for word in words if word in text]
        if matched:
            geo.append(canon)
            hit.append(canon)
            hit.extend(matched)
    for canon, words in LAYOUT_WORDS.items():
        matched = [word for word in words if word in text]
        if matched:
            layout.append(canon)
            hit.append(canon)
            hit.extend(matched)
    for canon, words in SEMANTIC_WORDS.items():
        if any(word in text for word in words):
            semantic.append(canon)
            hit.append(canon)
    for canon, words in EXTRA_WORDS.items():
        matched = [word for word in words if word in text]
        if matched:
            hit.append(canon)
            hit.extend(matched)
    return colors, geo, layout, semantic, hit


def _known_tags(extra: dict[str, dict[str, Any]]) -> set[str]:
    known: set[str] = set()
    for entry in extra.values():
        known.update(str(tag) for tag in (entry.get("tags") or []))
    return known


def _score(
    colors: set[str],
    geo: list[str],
    layout: list[str],
    semantic: list[str],
    table: dict[str, dict[str, Any]],
    extra: dict[str, dict[str, Any]],
    terms: set[str] | None = None,
) -> list[tuple[float, str, list[str]]]:
    """按给定诉求给每个 pattern 打分，返回 ``[(分数, code, 理由)]``，已排序。"""
    keys = set(terms or []) | set(semantic)
    scored: list[tuple[float, str, list[str]]] = []
    for code, attrs in table.items():
        score = 0.0
        weight = 0.0
        why: list[str] = []
        kuan = str(attrs.get("kuan") or code.split("-")[0])
        tags = set((extra.get(kuan) or {}).get("tags") or [])
        if colors:
            matched_colors = colors & set(attrs.get("colors") or [])
            if matched_colors:
                score += 3.0 * len(matched_colors) / len(colors)
                why.append("配色含" + "".join(sorted(matched_colors)))
            weight += 3.0
        has_tag = bool(tags & keys)
        if geo and not has_tag:
            entropy = float(attrs.get("entropy", 0.93))
            weight += 0.6
            for item in geo:
                if item == "几何":
                    score += 0.6 * float(min(max((0.95 - entropy) / 0.20, 0.0), 1.0))
                else:
                    score += 0.6 * float(min(max((entropy - 0.90) / 0.08, 0.0), 1.0))
        for item in layout:
            weight += 1.5
            if item == "对称" and attrs.get("sym") in ("p2", "p4", "p4m", "pm"):
                score += 1.5
                why.append("结构对称(" + str(attrs.get("sym", "")) + ")")
            if item == "满铺" and float(attrs.get("center_edge", 1)) < 1.25:
                score += 1.5
                why.append("满铺")
            if item == "中心" and float(attrs.get("center_edge", 1)) >= 1.25:
                score += 1.5
                why.append("中心团花")
            if item == "边框" and attrs.get("border"):
                score += 1.5
                why.append("带边饰")
            if item == "素净" and float(attrs.get("complexity", 0.5)) < 0.4:
                score += 1.5
                why.append("较素净")
            if item == "繁复" and float(attrs.get("complexity", 0.5)) > 0.6:
                score += 1.5
                why.append("较繁复")
        if keys:
            weight += 4.0
            matched_tags = tags & keys
            if matched_tags:
                # 按查询概念覆盖率给分：命中 2/3 个概念就是 0.67，避免一个词顶满。
                score += 4.0 * len(matched_tags) / len(keys)
                why.append("标签:" + "、".join(sorted(matched_tags)))
        if weight <= 0 or score <= 0:
            continue
        scored.append((score / weight, code, why))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return scored


def search(
    query: str,
    table: dict[str, dict[str, Any]],
    extra: dict[str, dict[str, Any]],
    top_k: int = 8,
    thumb_base: str = "/api/v1/patterns",
) -> dict[str, Any]:
    """文字 → 候选 pattern。``table`` 按 pattern code（如 ``008-1``）索引。"""
    colors, geo, layout, semantic, hit = _expand(query)
    if not table:
        return {
            "ok": False,
            "error": "attribute table not built",
            "hint": "运行 python scripts/build_pattern_attributes.py 生成属性表",
            "results": [],
        }

    known_tags = _known_tags(extra)
    answerable = [term for term in semantic if term in known_tags]
    unanswerable = [term for term in semantic if term not in known_tags]

    query_terms = set(hit) | {tag for tag in known_tags if tag and tag in (query or "")}
    scored = _score(colors, geo, layout, semantic, table, extra, terms=query_terms)

    fallback = False
    used = {"colors": sorted(colors), "geo": list(geo), "layout": list(layout)}
    if not scored and unanswerable:
        proxy_colors: set[str] = set()
        proxy_geo: set[str] = set()
        proxy_layout: set[str] = set()
        for term in unanswerable:
            proxy = MOTIF_PROXY.get(term) or {}
            proxy_colors |= set(proxy.get("colors") or [])
            proxy_geo |= set(proxy.get("geo") or [])
            proxy_layout |= set(proxy.get("layout") or [])
        if proxy_colors or proxy_geo or proxy_layout:
            scored = _score(
                proxy_colors,
                sorted(proxy_geo),
                sorted(proxy_layout),
                [],
                table,
                extra,
                terms=query_terms,
            )
            fallback = bool(scored)
            used = {
                "colors": sorted(proxy_colors),
                "geo": sorted(proxy_geo),
                "layout": sorted(proxy_layout),
            }

    results: list[dict[str, Any]] = []
    for score, code, why in scored[:top_k]:
        attrs = table.get(code, {})
        kuan = str(attrs.get("kuan") or code.split("-")[0])
        annotated = extra.get(kuan) or {}
        results.append(
            {
                "pattern_id": attrs.get("pattern_id", ""),
                "code": code,
                "kuan": kuan,
                "name": annotated.get("name") or attrs.get("name") or code,
                "library_name": attrs.get("name") or code,
                "score": round(float(score), 3),
                "tags": sorted(set(annotated.get("tags") or []) | set(attrs.get("colors") or [])),
                "swatch": attrs.get("swatch", []),
                "colors": attrs.get("colors", []),
                "reason": "；".join(why[:4]),
                "thumb_url": f"{thumb_base}/{attrs.get('pattern_id', '')}/reference-image"
                if attrs.get("pattern_id")
                else "",
            }
        )

    notes: list[str] = []
    if unanswerable:
        notes.append("本库暂未标注题材（" + "、".join(unanswerable) + "）。")
    if fallback:
        notes.append(
            "以下候选是按 "
            + "/".join(used["colors"] + used["geo"] + used["layout"])
            + " 推出来的近似结果，只保证像，不保证是同款。"
        )
    if geo and not fallback:
        notes.append("「" + "、".join(geo) + "」只能按线条疏密弱猜，不保证准。")
    if len(scored) > top_k:
        notes.append(f"共 {len(scored)} 款符合，这里给前 {top_k} 个。")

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
        "coverage": {
            "patterns_with_attrs": len(table),
            "patterns_with_semantic_tags": len(answerable),
        },
    }