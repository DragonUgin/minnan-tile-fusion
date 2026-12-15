# -*- coding: utf-8 -*-
"""命令行：建索引 / 认图 / 文本找 / 自检。

    python -m tileid.cli build  [--db 库目录] [--out index] [--version 20261119]
    python -m tileid.cli identify 图片.png [--json]
    python -m tileid.cli search 玫瑰纹
    python -m tileid.cli selfcheck
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tileid import engine
from tileid.core import StructureIndex, list_db_lines


def cmd_build(a):
    rows = list_db_lines(a.db)
    print(f"读库 {a.db}：{len(rows)} 张图")
    idx = StructureIndex.build(rows, a.db)
    idx.save(a.out, version=a.version)
    print(f"索引已写入 {a.out}：{idx.T.shape}，款 {len(set(idx.patterns))}")


def cmd_identify(a):
    r = engine.identify_image(a.image, a.top_k)
    if a.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return
    if not r.get("ok"):
        print("失败：", r)
        return
    print(f"\n判定：{r['decision']}")
    print(f"理由：{r['reason']}")
    if r.get("color"):
        c = r["color"]
        print(f"配色：{c.get('id')} / {c.get('status')}"
              + (f"（差 {c.get('delta')}，色相偏 {c.get('theta')}°，库里 {c.get('colorways_in_db')} 个配色）"
                 if c.get("delta") is not None else ""))
    print("\n候选：")
    for c in r["candidates"]:
        pal = c.get("palette") or {}
        extra = f" 配色差 {pal.get('delta')}" if pal else ""
        print(f"  {c['pattern_id']}  结构 {c['structure']:.3f}  配色 {c['color_id']}"
              f"  {c['color_status']}{extra}")


def cmd_search(a):
    r = engine.search_text(a.query, a.top_k)
    print(json.dumps(r, ensure_ascii=False, indent=2))


def cmd_selfcheck(a):
    from tileid.server import selfcheck
    r = selfcheck()
    print(json.dumps(r, ensure_ascii=False, indent=2))
    # 自检不通过要**返回非零退出码**，否则脚本里 `if errorlevel 1` 抓不到
    return 0 if r.get("ok") else 1


def main():
    ap = argparse.ArgumentParser(prog="tileid")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="从库目录重建索引")
    b.add_argument("--db", default=engine.DB_ROOT)
    b.add_argument("--out", default=engine.INDEX_DIR)
    b.add_argument("--version", default="unknown")
    b.set_defaults(fn=cmd_build)

    i = sub.add_parser("identify", help="识别一张图")
    i.add_argument("image")
    i.add_argument("--top-k", type=int, default=5)
    i.add_argument("--json", action="store_true")
    i.set_defaults(fn=cmd_identify)

    s = sub.add_parser("search", help="文本找砖")
    s.add_argument("query")
    s.add_argument("--top-k", type=int, default=5)
    s.set_defaults(fn=cmd_search)

    c = sub.add_parser("selfcheck", help="自检")
    c.set_defaults(fn=cmd_selfcheck)

    a = ap.parse_args()
    sys.exit(a.fn(a) or 0)


if __name__ == "__main__":
    main()
