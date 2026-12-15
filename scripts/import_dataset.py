"""数据集热导入命令行。

示例：
  python scripts/import_dataset.py D:\\新花砖.zip --site "鼓浪屿-某某宅" --dry-run
  python scripts/import_dataset.py D:\\新花砖\\  --site "鼓浪屿-某某宅"
  python scripts/import_dataset.py D:\\新花砖.zip --limit 5 --batch mycrawl-01
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.dataset_import import import_dataset  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="把 zip / 文件夹里的花砖图导入数据库并热更新通道B索引")
    parser.add_argument("source", help="zip 文件或图片文件夹")
    parser.add_argument("--site", default="", help="默认地点名（文件名或 manifest.csv 里的优先）")
    parser.add_argument("--dry-run", action="store_true", help="只扫描不写库")
    parser.add_argument("--limit", type=int, default=0, help="最多导入多少张，0=不限")
    parser.add_argument("--batch", default=None, help="批次名，默认按时间生成")
    parser.add_argument("--actor", default="root", help="用哪个账号作为上传者（默认 root）")
    args = parser.parse_args()

    report = import_dataset(
        args.source,
        site_name=args.site,
        dry_run=args.dry_run,
        limit=args.limit or None,
        batch_id=args.batch,
        actor_username=args.actor,
    )
    print(json.dumps(report.__dict__, ensure_ascii=False, indent=2, default=str))
    return 0 if not report.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
