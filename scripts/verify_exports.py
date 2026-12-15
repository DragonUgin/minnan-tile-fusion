#!/usr/bin/env python3
"""校验 E2E 导出的 JSON / CSV / ZIP 内容与公式注入防护。"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

RISKY_PREFIXES = ("=", "+", "-", "@")


def check_json(path: Path) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != "tile-export/v1":
        raise ValueError("JSON schema_version 不是 tile-export/v1")
    tasks = document.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise ValueError("JSON tasks 为空")
    first = tasks[0]
    for field in ("id", "status", "current_asset_version_id"):
        if not first.get(field):
            raise ValueError(f"JSON task 缺少 {field}")
    return {"tasks": len(tasks), "review_actions": bool(tasks[0].get("review_actions"))}


def check_csv(path: Path) -> dict:
    text = path.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    if not rows:
        raise ValueError("CSV 没有数据行")
    headers = reader.fieldnames or []
    for required in ("task_id", "status", "final_outcome"):
        if required not in headers:
            raise ValueError(f"CSV 缺少列 {required}")
    risky = []
    for row_index, row in enumerate(rows, start=2):
        for column, value in row.items():
            if isinstance(value, str) and value and value.startswith(RISKY_PREFIXES):
                risky.append({"row": row_index, "column": column, "value": value})
    if risky:
        raise ValueError(f"CSV 存在未转义的公式前缀: {risky[:3]}")
    return {"rows": len(rows), "columns": len(headers)}


def check_zip(path: Path) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        for required in ("manifest.json", "data.json"):
            if required not in names:
                raise ValueError(f"ZIP 缺少 {required}")
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        if manifest.get("schema_version") != "tile-export-manifest/v1":
            raise ValueError("ZIP manifest schema 不正确")
        entries = manifest.get("entries")
        if not isinstance(entries, list) or not entries:
            raise ValueError("ZIP manifest entries 为空")
        document = json.loads(archive.read("data.json").decode("utf-8"))
        tasks = document.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            raise ValueError("ZIP data.json tasks 为空")
        asset_entries = sorted(name for name in names if name.startswith("tasks/"))
    return {"entries": len(entries), "tasks": len(tasks), "assets": len(asset_entries)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", required=True, help="E2E 导出文件目录")
    args = parser.parse_args()
    directory = Path(args.dir)
    summary: dict[str, dict] = {}
    try:
        summary["json"] = check_json(directory / "export.json")
        summary["csv"] = check_csv(directory / "export.csv")
        summary["zip"] = check_zip(directory / "export.zip")
    except Exception as exc:  # noqa: BLE001 - 统一输出失败原因
        print(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "summary": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())