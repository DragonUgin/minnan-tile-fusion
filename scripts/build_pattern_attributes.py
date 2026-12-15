#!/usr/bin/env python3
"""构建按「款|色」粒度的检索属性表。

结构属性（对称 / 疏密 / 边框 / 构图 / 复杂度）直接继承识别层 B 的 150 款属性，
因为同款不同色共享同一套结构；配色（swatch / colors）用本库每个 pattern 自己
的库内训练样本图重算，因此「同款异色」可以被文字检索区分。人工题材标注同样
复用 B 的 attributes_extra.json。

只读取数据库与受控资产，不修改库；输出为静态 JSON，随代码一起分发。

    .\\.venv\\Scripts\\python.exe scripts\\build_pattern_attributes.py ^
        --b-package <B 包目录>
"""
from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import numpy as np
from app.algorithms.palette import color_names_of, swatch_of_rgb
from PIL import Image

SCHEMA_VERSION = 1
SAMPLE_SQL = """
SELECT p.id, p.code, p.name, a.storage_key
FROM patterns p
JOIN sample_patterns sp
  ON sp.pattern_id = p.id
 AND sp.label_role = 'primary'
 AND sp.confirmation_status = 'confirmed'
 AND sp.deleted_at IS NULL
JOIN samples s
  ON s.id = sp.sample_id
 AND s.deleted_at IS NULL
 AND s.label_status = 'confirmed'
 AND s.training_eligible = 1
 AND s.split = 'train'
JOIN assets a
  ON a.id = s.asset_id
 AND a.status = 'active'
WHERE p.status = 'active'
  AND p.deleted_at IS NULL
ORDER BY p.code, s.relative_path, s.id
"""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="构建款|色粒度检索属性表")
    parser.add_argument("--b-package", required=True, help="识别层 B 交付包目录")
    parser.add_argument("--database", default=str(PROJECT_ROOT / "var/db/standard.db"))
    parser.add_argument("--storage-root", default=str(PROJECT_ROOT / "var-standard"))
    parser.add_argument(
        "--out", default=str(PROJECT_ROOT / "backend/app/data/pattern_attributes.json")
    )
    parser.add_argument(
        "--extra-out", default=str(PROJECT_ROOT / "backend/app/data/attributes_extra.json")
    )
    return parser.parse_args()


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise SystemExit(f"缺少文件：{path}")
    return json.loads(path.read_text(encoding="utf-8"))


def first_sample_per_pattern(database: Path) -> dict[str, dict[str, Any]]:
    if not database.is_file():
        raise SystemExit(f"数据库不存在：{database}")
    connection = sqlite3.connect(database)
    try:
        rows = connection.execute(SAMPLE_SQL).fetchall()
    finally:
        connection.close()
    result: dict[str, dict[str, Any]] = {}
    for pattern_id, code, name, storage_key in rows:
        if code in result:
            continue
        result[code] = {
            "pattern_id": str(pattern_id),
            "name": str(name),
            "storage_key": str(storage_key),
        }
    return result


def swatch_for(storage_root: Path, storage_key: str) -> list[str]:
    path = storage_root / storage_key
    if not path.is_file():
        raise FileNotFoundError(str(path))
    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB"), dtype=np.uint8)
    return swatch_of_rgb(rgb)


def build(args: argparse.Namespace) -> dict[str, Any]:
    package = Path(args.b_package)
    structure = load_json(package / "index" / "attributes.json")
    extra = load_json(package / "data" / "attributes_extra.json")

    samples = first_sample_per_pattern(Path(args.database))
    storage_root = Path(args.storage_root)
    patterns: dict[str, dict[str, Any]] = {}
    inherited: list[str] = []
    fallback: list[str] = []
    failed: list[dict[str, str]] = []

    for code, record in sorted(samples.items()):
        kuan = code.split("-")[0]
        source = structure.get(kuan)
        if source is None:
            identified = extra.get(kuan) or {}
            colors = [name for name in (identified.get("tags") or []) if name in _COLOR_NAMES]
            swatch: list[str] = []
            inheritance = "b-missing"
            inherited.append(code)
        else:
            inheritance = "b-structure"
            swatch = []
            colors = []
        try:
            swatch = swatch_for(storage_root, record["storage_key"])
            colors = color_names_of(swatch, limit=2) or colors
            color_source = "library-sample"
        except Exception as exc:  # noqa: BLE001 - 单张图失败不阻断整表构建
            failed.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})
            fallback.append(code)
            color_source = "missing"
        entry: dict[str, Any] = {
            "pattern_id": record["pattern_id"],
            "code": code,
            "kuan": kuan,
            "name": record["name"],
            "swatch": swatch,
            "colors": colors,
            "color_source": color_source,
            "structure_source": inheritance,
        }
        for key in ("sym", "entropy", "energy", "center_edge", "border", "border_pct", "complexity"):
            if source is not None and key in source:
                entry[key] = source[key]
        patterns[code] = entry

    return {
        "schema_version": SCHEMA_VERSION,
        "source": {
            "b_package": str(package),
            "database": str(args.database),
            "structure_kuans": len(structure),
            "annotated_kuans": len(extra),
            "patterns": len(patterns),
            "inherited_structure": len([code for code in patterns if patterns[code]["structure_source"] == "b-structure"]),
            "library_sample_colors": len([code for code in patterns if patterns[code]["color_source"] == "library-sample"]),
            "color_fallback": sorted(fallback),
            "b_missing_kuans": sorted(inherited),
            "failed": failed,
        },
        "patterns": patterns,
    }


_COLOR_NAMES = {
    "白", "米", "灰", "黑", "黄", "橙", "红", "粉", "绿", "青", "蓝", "紫",
}


def main() -> int:
    args = parse_args()
    payload = build(args)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    extra_src = Path(args.b_package) / "data" / "attributes_extra.json"
    extra_out = Path(args.extra_out)
    extra_out.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(extra_src, extra_out)

    source = payload["source"]
    print(f"patterns={source['patterns']} 结构继承={source['inherited_structure']} "
          f"本库取色={source['library_sample_colors']} 取色失败={len(source['failed'])}")
    print(f"输出：{out}")
    print(f"输出：{extra_out}")
    if source["failed"]:
        for item in source["failed"][:10]:
            print(f"  失败 {item['code']}: {item['error']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())