# -*- coding: utf-8 -*-
"""数据库适配层：同时认两种库结构。

**旧结构（20261119，编号版）**
    花砖库_编号版_20261119/
        款003/003-1-001-01-2.png          ← 目录名带款号，文件名即档号
        款004/...
    元数据：`_索引.csv`、`_款清单.csv`、`data/attributes.auto.json`

**新结构（20261123，登记表版）**
    花砖库_20261123_2118/
        images/0001_IMG_xxx_c00.png        ← 平铺，文件名=序号_原始名，**不含款号**
        images/0206_003-1-001-01-2（基准图）.png
        档号登记表.csv                      ← 档号/款/色/相对路径/等级/权利/地点
        基准图清单.csv                      ← 每「款|色」一张基准图
        _基准图.json

两者差异全部收在这一层，上层（build / 检索 / 出图 / 元数据）只认
`DB.records()` 给出的统一记录：

    {"code": "003-1-001-01-2", "kuan": "003", "color": "1",
     "file": "images/0206_...png",   # 相对 root
     "base": True/False, "level": "A", "rights": "仅内部",
     "place": "鼓浪屿·内厝澳路57-3", "source": "自采", "w": 1024, "h": 1024}
"""
from __future__ import annotations

import csv
import json
import os
import re
from collections import defaultdict

_CODE_RE = re.compile(r"^(\d{3})-(\d)-(\d{3})-(\d{2})-(\d)")


def parse_code(code: str):
    m = _CODE_RE.match(code or "")
    if not m:
        return None
    return {"pattern": m.group(1), "color": m.group(2), "place": m.group(3),
            "pos": m.group(4), "role": m.group(5)}


def code_dir(code: str) -> str:
    """旧结构：档号 → 目录名。新结构不用它（保留兼容）。"""
    return "款" + (code or "").split("-")[0]


def detect(root: str) -> str:
    """返回 "registry" | "legacy" | "unknown"。"""
    if os.path.isfile(os.path.join(root, "档号登记表.csv")):
        return "registry"
    try:
        for d in os.listdir(root):
            if d.startswith("款") and os.path.isdir(os.path.join(root, d)):
                return "legacy"
    except Exception:
        pass
    return "unknown"


class DB:
    """统一读取接口。"""

    def __init__(self, root: str):
        self.root = root
        self.mode = detect(root)
        self._recs = None
        self._by_code = None
        self._by_file = None
        self._base = None

    # ------------------------------------------------ 记录
    def records(self) -> list[dict]:
        if self._recs is None:
            if self.mode == "registry":
                self._recs = self._load_registry()
            elif self.mode == "legacy":
                self._recs = self._load_legacy()
            else:
                self._recs = []          # 交付包里不带库原片，属于正常情况
            self._by_code = defaultdict(list)
            self._by_file = {}
            for r in self._recs:
                self._by_code[r["code"]].append(r)
                self._by_file[r["file"]] = r
        return self._recs

    def _load_registry(self) -> list[dict]:
        p = os.path.join(self.root, "档号登记表.csv")
        # 基准图以「基准图清单.csv」为准：176 组里有 33 组的基准图**复用了原图**，
        # 文件名里并不含"基准图"三个字，只靠文件名判断会漏掉它们。
        base_paths = set()
        bp = os.path.join(self.root, "基准图清单.csv")
        if os.path.isfile(bp):
            with open(bp, encoding="utf-8-sig") as fh:
                for row in csv.DictReader(fh):
                    q = (row.get("包内路径") or "").replace("\\", "/").strip()
                    if q:
                        base_paths.add(q)
        out = []
        with open(p, encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                rel = (row.get("相对路径") or "").replace("\\", "/").strip()
                if not rel:
                    continue
                code = (row.get("档号") or "").strip()
                kuan = (row.get("款") or (parse_code(code) or {}).get("pattern") or "").strip()
                if not kuan:
                    continue
                name = (row.get("文件名") or "").strip()
                out.append({
                    "code": code, "kuan": kuan, "color": (row.get("色") or "").strip(),
                    "file": rel, "name": name,
                    "base": (rel in base_paths) or ("基准图" in name),
                    "level": (row.get("等级") or "").strip(),
                    "rights": (row.get("权利") or "").strip(),
                    "place": (row.get("地点名") or "").strip(),
                    "source": (row.get("来源") or "").strip(),
                    "w": _int(row.get("宽")), "h": _int(row.get("高")),
                })
        return out

    def _load_legacy(self) -> list[dict]:
        out = []
        if not os.path.isdir(self.root):
            return out
        for d in sorted(os.listdir(self.root)):
            p = os.path.join(self.root, d)
            if not (os.path.isdir(p) and d.startswith("款")):
                continue
            for f in sorted(os.listdir(p)):
                if not f.lower().endswith((".png", ".jpg", ".jpeg")):
                    continue
                code = os.path.splitext(f)[0]
                m = parse_code(code)
                out.append({
                    "code": code, "kuan": m["pattern"] if m else d[1:],
                    "color": m["color"] if m else "?", "file": d + "/" + f, "name": f,
                    "base": True, "level": "", "rights": "", "place": "", "source": "",
                    "w": 0, "h": 0,
                })
        return out

    # ------------------------------------------------ 查询
    def bases(self) -> list[dict]:
        """基准图（每「款|色」一张）。旧结构里所有图都算基准。"""
        if self._base is None:
            recs = self.records()
            b = [r for r in recs if r["base"]]
            if not b:                      # 新库若没标基准图，退回每组第一张
                seen = set()
                for r in recs:
                    k = (r["kuan"], r["color"])
                    if k not in seen:
                        seen.add(k)
                        b.append(dict(r, base=True))
            self._base = b
        return self._base

    def by_code(self, code: str) -> list[dict]:
        self.records()
        return self._by_code.get(code, [])

    def by_file(self, rel_or_name: str) -> dict | None:
        self.records()
        key = (rel_or_name or "").replace("\\", "/")
        r = self._by_file.get(key)
        if r:
            return r
        for k, v in self._by_file.items():     # 允许只给 basename
            if k.endswith("/" + key) or os.path.basename(k) == key:
                return v
        return None

    def resolve(self, rel: str) -> str:
        return os.path.join(self.root, (rel or "").replace("/", os.sep))

    def base_for_kuan(self, kuan: str) -> dict | None:
        for r in self.bases():
            if r["kuan"] == kuan:
                return r
        return None

    def thumb_file(self, rec: dict) -> str:
        """缩略图文件名：按图片 basename 命名（两种结构统一）。"""
        return os.path.splitext(os.path.basename(rec["file"]))[0] + ".jpg"

    def stats(self) -> dict:
        recs = self.records()
        kuan = {r["kuan"] for r in recs}
        groups = {(r["kuan"], r["color"]) for r in recs}
        return {"mode": self.mode, "root": self.root, "images": len(recs),
                "kuan": len(kuan), "groups": len(groups), "bases": len(self.bases())}


def _int(v):
    try:
        return int(float(v))
    except Exception:
        return 0


def open_db(root: str) -> DB:
    return DB(root)
