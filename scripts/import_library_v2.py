#!/usr/bin/env python3
"""导入新花砖库（「款|色」粒度）并训练/发布真实模型。

与 v1 的差别：
- 类别粒度是「款|色」，每个类别一份基准图 + 若干训练图；
- 基准图只作为候选比对基准（reference_image），不进入训练数据集；
- 训练图只取档号登记表中等级为 A/B 且非「清洗前」小图；
- 无训练图的类别用基准图补位（配方里 base_fallback=true，属显式例外）。

只读取原始素材库；数据库写入与模型发布全部复用既有服务。
运行示例：

    .\\.venv\\Scripts\\python.exe scripts\\import_library_v2.py ^
        --library <花砖库目录> --plan var/library_v2/plan.json ^
        --database-url sqlite:///./var/db/standard.db
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(PROJECT_ROOT / "backend"))
sys.path.insert(0, str(SCRIPT_DIR))

import import_reference_library as base

LIBRARY_ID = "花砖库_20261123_2118"
CAPTURE_BATCH_ID = "library-20261123"
REGISTRY_FILENAME = "档号登记表.csv"
BASE_LIST_FILENAME = "基准图清单.csv"
REGISTRY_HEADERS = (
    "档号",
    "款",
    "色",
    "地",
    "位",
    "角",
    "文件名",
    "相对路径",
    "地点名",
    "来源",
    "等级",
    "宽",
    "高",
    "备注",
)


@dataclass(frozen=True)
class RegistryImage:
    relative_path: str
    archive_no: str
    kuan: str
    color: str
    site_code: str
    spot_code: str
    corner_code: str
    site_name: str
    source: str
    grade: str
    width: int
    height: int
    remark: str
    original_filename: str


@dataclass(frozen=True)
class PlanClass:
    code: str
    kuan: str
    color: str
    base: str
    train: tuple[str, ...]
    base_fallback: bool


@dataclass(frozen=True)
class Plan:
    source: Path
    classes: tuple[PlanClass, ...]


@dataclass
class LibraryScan:
    root: Path
    registry: dict[str, RegistryImage]
    plan: Plan
    sha256: str
    used_images: dict[str, tuple[str, int]] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)


class Fingerprint:
    """供 base._train_or_reuse 复用版本命名的最小扫描指纹。"""

    def __init__(self, sha256: str) -> None:
        self.sha256 = sha256


def _fail(message: str) -> None:
    raise base.ImportFailure(message)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", required=True, help="花砖库根目录（只读）")
    parser.add_argument("--plan", required=True, help="导入配方 JSON（var/library_v2/plan.json）")
    parser.add_argument("--database-url", help="覆盖 APP_DATABASE_URL")
    parser.add_argument("--skip-model", action="store_true", help="仅导入样本，不训练模型")
    parser.add_argument("--force-retrain", action="store_true", help="即使数据集哈希相同也重新训练")
    parser.add_argument("--report", help="汇总 JSON 输出路径（默认 var/library_v2/import-report.json）")
    return parser.parse_args()


def _load_plan(path: Path) -> Plan:
    if not path.is_file():
        _fail(f"导入配方不存在：{path.as_posix()}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise base.ImportFailure("导入配方不是合法 JSON") from exc
    source = Path(str(payload.get("source") or "")).expanduser()
    raw_classes = payload.get("classes")
    if not isinstance(raw_classes, dict) or not raw_classes:
        _fail("导入配方缺少非空 classes")
    classes: list[PlanClass] = []
    for code, entry in sorted(raw_classes.items()):
        if not isinstance(entry, dict):
            _fail(f"配方类别 {code} 必须为对象")
        kuan = str(entry.get("kuan") or "")
        color = str(entry.get("color") or "")
        if f"{kuan}-{color}" != code:
            _fail(f"配方类别 {code} 的款/色与编码不一致")
        base_path = base._normalize_relative(str(entry.get("base") or ""))
        train = entry.get("train")
        if not isinstance(train, list) or not train:
            _fail(f"配方类别 {code} 至少需要 1 张训练图")
        train_paths = tuple(base._normalize_relative(str(item)) for item in train)
        if len(set(train_paths)) != len(train_paths):
            _fail(f"配方类别 {code} 的训练图存在重复")
        classes.append(
            PlanClass(
                code=code,
                kuan=kuan,
                color=color,
                base=base_path,
                train=train_paths,
                base_fallback=bool(entry.get("base_fallback")),
            )
        )
    if not source.is_dir():
        _fail("配方 source 指向的花砖库目录不存在")
    return Plan(source=source, classes=tuple(classes))


def _scan_registry(root: Path) -> dict[str, RegistryImage]:
    rows = base._read_csv(root / REGISTRY_FILENAME, REGISTRY_HEADERS, REGISTRY_FILENAME)
    if not rows:
        _fail("档号登记表.csv 为空")
    registry: dict[str, RegistryImage] = {}
    for row in rows:
        relative = base._normalize_relative(row["相对路径"])
        if relative in registry:
            _fail(f"档号登记表.csv 存在重复相对路径：{relative}")
        registry[relative] = RegistryImage(
            relative_path=relative,
            archive_no=row["档号"],
            kuan=row["款"],
            color=row["色"],
            site_code=row["地"],
            spot_code=row["位"],
            corner_code=row["角"],
            site_name=row["地点名"],
            source=row["来源"],
            grade=row["等级"],
            width=_optional_int(row["宽"]),
            height=_optional_int(row["高"]),
            remark=row["备注"],
            original_filename=row["文件名"],
        )
    return registry


def _optional_int(value: str) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _scan_library(args: argparse.Namespace) -> LibraryScan:
    plan = _load_plan(Path(args.plan).expanduser().resolve())
    root = Path(args.library).expanduser().resolve()
    if root != plan.source.resolve():
        _fail("--library 与配方 source 不一致，拒绝混用两套库")
    registry = _scan_registry(root)

    used: dict[str, tuple[str, int]] = {}
    for item in plan.classes:
        for relative in (item.base, *item.train):
            if relative not in registry:
                _fail(f"配方引用的图像不在档号登记表中：{relative}")
            if relative in used:
                continue
            path = root.joinpath(*PurePosixPath(relative).parts)
            if not path.is_file() or path.is_symlink():
                _fail(f"花砖库缺少配方引用的图像：{relative}")
            used[relative] = base._sha256_file(path)

    fingerprint = [
        {
            "relative_path": relative,
            "sha256": digest,
            "byte_size": size,
        }
        for relative, (digest, size) in sorted(used.items())
    ]
    library_sha256 = hashlib.sha256(
        base._canonical_bytes({"library_id": LIBRARY_ID, "images": fingerprint})
    ).hexdigest()
    base_samples = {item.base for item in plan.classes}
    train_samples = {path for item in plan.classes for path in item.train}
    stats = {
        "patterns": len(plan.classes),
        "images": len(used),
        "bytes": sum(size for _, size in used.values()),
        "base_images": len(base_samples),
        "train_images": len(train_samples),
        "fallback_patterns": sum(1 for item in plan.classes if item.base_fallback),
    }
    return LibraryScan(
        root=root,
        registry=registry,
        plan=plan,
        sha256=library_sha256,
        used_images=used,
        stats=stats,
    )


def _governance(
    image: RegistryImage, *, role: str, class_code: str, reference: bool
) -> dict[str, Any]:
    return {
        "library_id": LIBRARY_ID,
        "role": role,
        "class_code": class_code,
        "kuan": image.kuan,
        "color": image.color,
        "site_code": image.site_code,
        "spot_code": image.spot_code,
        "corner_code": image.corner_code,
        "site_name": image.site_name,
        "archive_no": image.archive_no,
        "original_filename": image.original_filename,
        "relative_path": image.relative_path,
        "grade": image.grade,
        "source": image.source,
        "remark": image.remark,
        "reference_image": reference,
    }


def _find_asset(session: Any, image: RegistryImage, sha256: str) -> Any:
    from app.models import Asset
    from sqlalchemy import select

    candidates = session.scalars(
        select(Asset)
        .where(
            Asset.sha256 == sha256,
            Asset.kind == "original",
            Asset.status == "active",
            Asset.deleted_at.is_(None),
        )
        .order_by(Asset.created_at.asc(), Asset.id.asc())
    ).all()
    for asset in candidates:
        metadata = asset.metadata_json or {}
        if (
            metadata.get("reference_library") == LIBRARY_ID
            and metadata.get("relative_path") == image.relative_path
        ):
            return asset
    return None


def _import_library(session: Any, storage: Any, audit: Any, actor: Any, scan: LibraryScan) -> dict[str, Any]:
    from app.algorithms.dataset import SampleRecord
    from app.core.security import utc_now
    from app.models import Asset, Pattern, Sample, SamplePattern
    from app.services.assets import AssetService
    from sqlalchemy import select

    now = utc_now()
    assets_service = AssetService()
    counts = {
        "patterns_created": 0,
        "patterns_reused": 0,
        "samples_created": 0,
        "samples_reused": 0,
        "assets_created": 0,
        "assets_reused": 0,
        "links_created": 0,
        "links_revived": 0,
        "base_samples": 0,
        "train_samples": 0,
        "fallback_samples": 0,
    }
    pattern_by_code: dict[str, Any] = {}
    asset_by_sample: dict[str, Any] = {}
    records: list[SampleRecord] = []
    items: list[dict[str, Any]] = []
    excluded_from_training: list[dict[str, str]] = []

    with session.begin():
        for item in scan.plan.classes:
            train_count = len(item.train)
            description = (
                f"款={item.kuan}；色={item.color}；"
                f"基准图=1；训练图={train_count}"
                + ("（基准图补位）" if item.base_fallback else "")
            )
            pattern = session.scalar(select(Pattern).where(Pattern.code == item.code))
            if pattern is None:
                pattern = Pattern(
                    code=item.code,
                    name=f"闽南花砖·款{item.kuan}色{item.color}",
                    description=description,
                    status="active",
                )
                session.add(pattern)
                session.flush()
                counts["patterns_created"] += 1
            else:
                if pattern.deleted_at is not None:
                    _fail(f"类别 {item.code} 对应图案已删除，拒绝复用历史删除记录")
                if not (pattern.name or "").strip():
                    pattern.name = f"闽南花砖·款{item.kuan}色{item.color}"
                if not (pattern.description or "").strip():
                    pattern.description = description
                if pattern.status != "active":
                    pattern.status = "active"
                counts["patterns_reused"] += 1
            pattern_by_code[item.code] = pattern

        for item in scan.plan.classes:
            base_role = "train" if item.base_fallback else "base"
            plan_entries: list[tuple[str, str, bool]] = [(item.base, base_role, item.base_fallback)]
            for relative in item.train:
                if relative == item.base:
                    continue
                plan_entries.append((relative, "train", False))
            for relative, role, fallback in plan_entries:
                image = scan.registry[relative]
                sha256 = scan.used_images[relative][0]
                sample = session.scalar(
                    select(Sample).where(
                        Sample.source == "import-v2",
                        Sample.data_origin == "real",
                        Sample.relative_path == relative,
                        Sample.deleted_at.is_(None),
                    )
                )
                if sample is None:
                    asset = _find_asset(session, image, sha256)
                    if asset is None:
                        path = scan.root.joinpath(*PurePosixPath(relative).parts)
                        data = path.read_bytes()
                        if hashlib.sha256(data).hexdigest() != sha256:
                            _fail(f"导入前读取的图像哈希与扫描结果不一致：{relative}")
                        stored = storage.store_image(
                            io.BytesIO(data), PurePosixPath(relative).name, "original"
                        )
                        if stored.sha256 != sha256:
                            _fail(f"受控资产哈希与原始图像不一致：{relative}")
                        asset = assets_service.create_image(session, actor, stored, "original")
                        asset.metadata_json = {
                            **(stored.metadata or {}),
                            "reference_library": LIBRARY_ID,
                            "relative_path": relative,
                            "original_filename": stored.original_filename,
                        }
                        session.flush()
                        counts["assets_created"] += 1
                    else:
                        counts["assets_reused"] += 1
                    sample = Sample(
                        asset_id=asset.id,
                        source="import-v2",
                        data_origin="real",
                        physical_tile_id=image.archive_no,
                        capture_batch_id=CAPTURE_BATCH_ID,
                        variant="reference" if role == "base" else "normal",
                        split="train",
                        relative_path=relative,
                        sha256=sha256,
                        label_status="confirmed",
                        training_eligible=True,
                        confirmed_by=actor.id,
                        confirmed_at=now,
                        governance_json=_governance(
                            image,
                            role=role,
                            class_code=item.code,
                            reference=(role == "base" or fallback),
                        ),
                    )
                    session.add(sample)
                    session.flush()
                    counts["samples_created"] += 1
                else:
                    asset = session.get(Asset, sample.asset_id)
                    if asset is None or asset.sha256 != sha256:
                        _fail(f"已有样本的资产哈希不一致：{relative}")
                    counts["samples_reused"] += 1
                asset_by_sample[sample.id] = asset
                counts["base_samples" if role == "base" else "train_samples"] += 1

                link = session.get(SamplePattern, (sample.id, pattern_by_code[item.code].id, "primary"))
                if link is None:
                    session.add(
                        SamplePattern(
                            sample_id=sample.id,
                            pattern_id=pattern_by_code[item.code].id,
                            label_role="primary",
                            mapping_source="library-import-v2",
                            confirmation_status="confirmed",
                            confirmed_by=actor.id,
                            confirmed_at=now,
                        )
                    )
                    counts["links_created"] += 1
                else:
                    if link.deleted_at is not None:
                        link.deleted_at = None
                        counts["links_revived"] += 1
                    link.mapping_source = "library-import-v2"
                    link.confirmation_status = "confirmed"
                    link.confirmed_by = actor.id
                    link.confirmed_at = now

                if role == "base" and not fallback:
                    excluded_from_training.append(
                        {
                            "relative_path": relative,
                            "class_code": item.code,
                            "reason": "base_reference_only",
                        }
                    )
                    continue
                records.append(
                    SampleRecord(
                        sample_id=sample.id,
                        pattern_id=item.code,
                        physical_tile_id=image.archive_no,
                        capture_batch_id=CAPTURE_BATCH_ID,
                        split="train",
                        variant="normal",
                        data_origin="real",
                        sha256=sha256,
                        is_unknown=False,
                    )
                )
                items.append(
                    {
                        "sample_id": sample.id,
                        "pattern_id": item.code,
                        "physical_tile_id": image.archive_no,
                        "capture_batch_id": CAPTURE_BATCH_ID,
                        "split": "train",
                        "source": "import-v2",
                        "sha256": sha256,
                        "relative_path": relative,
                        "variant": "normal",
                        "is_unknown": False,
                    }
                )
                if fallback:
                    counts["fallback_samples"] += 1


        audit.record(
            session,
            actor,
            "reference_library_v2.import",
            "reference_library",
            None,
            details={
                "library_id": LIBRARY_ID,
                "library_sha256": scan.sha256,
                "stats": dict(scan.stats),
                "counts": dict(counts),
                "excluded_from_training": len(excluded_from_training),
            },
        )

    return {
        "counts": counts,
        "patterns": pattern_by_code,
        "assets": asset_by_sample,
        "records": records,
        "items": items,
        "excluded_from_training": excluded_from_training,
    }


def _build_mapping_manifest(
    scan: LibraryScan, actor: Any, imported: dict[str, Any]
) -> dict[str, Any]:
    from app.algorithms.dataset import check_isolation

    conflicts = check_isolation(imported["records"])
    if conflicts:
        _fail("导入后隔离检查未通过：" + json.dumps(conflicts, ensure_ascii=False))
    return {
        "schema_version": "tile-real-mapping/v1",
        "data_origin": "real",
        "confirmed": True,
        "confirmed_by": actor.username,
        "confirmed_at": datetime.now(UTC).isoformat(),
        "library": {
            "id": LIBRARY_ID,
            "path": str(scan.root),
            "sha256": scan.sha256,
            "stats": dict(scan.stats),
        },
        "coverage": {
            "patterns_total": scan.stats["patterns"],
            "base_images": scan.stats["base_images"],
            "train_images": scan.stats["train_images"],
            "fallback_patterns": scan.stats["fallback_patterns"],
            "images_total": scan.stats["images"],
        },
        "items": imported["items"],
        "isolation": {
            "checked": True,
            "passed": True,
            "rules": list(base.REFERENCE_RULES),
            "conflicts": [],
        },
        "excluded": imported["excluded_from_training"],
        "note": (
            "基准图仅作候选比对基准（governance.reference_image=true），不进入训练数据集；"
            "无训练图的类别按配方用基准图补位，属显式例外。"
        ),
    }


def main() -> int:
    args = _parse_args()
    if args.database_url:
        os.environ["APP_DATABASE_URL"] = args.database_url
    base._run_migrations()

    from app.algorithms.config import AlgorithmConfig
    from app.algorithms.dataset import build_dataset_manifest
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.services.audit import AuditService
    from app.storage.local import LocalStorage

    scan = _scan_library(args)
    settings = get_settings()
    storage = LocalStorage(settings)
    audit = AuditService()

    with SessionLocal() as session:
        actor = base._select_actor(session)
        imported = _import_library(session, storage, audit, actor, scan)
        mapping_manifest = _build_mapping_manifest(scan, actor, imported)
        mapping_hash = base._hash_of(mapping_manifest)
        mapping_path = PROJECT_ROOT / "var" / "library_v2" / "mapping-manifest.json"
        base._write_json_atomic(mapping_path, mapping_manifest)

        summary: dict[str, Any] = {
            "library_id": LIBRARY_ID,
            "library_sha256": scan.sha256,
            "stats": dict(scan.stats),
            "counts": imported["counts"],
            "excluded_from_training": len(imported["excluded_from_training"]),
            "mapping_manifest": str(mapping_path),
            "mapping_manifest_hash": mapping_hash,
            "model_version": None,
            "dataset_manifest_hash": None,
            "training": {"used": len(imported["items"]), "excluded": 0},
            "model_reused": False,
            "dataset_items_inserted": 0,
        }
        if args.skip_model:
            _write_report(args, summary)
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        config_record = base._latest_published_config(session)
        try:
            config = AlgorithmConfig.from_dict(config_record.config_json)
        except Exception as exc:
            raise base.ImportFailure("已发布配置不是合法 AlgorithmConfig") from exc

        dataset_manifest = build_dataset_manifest(
            imported["records"], seed=config.vocabulary.seed
        )
        if dataset_manifest.get("data_origin") != "real":
            _fail("数据集 manifest 的 data_origin 必须为 real")
        if not dataset_manifest.get("isolation", {}).get("passed"):
            _fail("数据集 manifest 的隔离检查未通过")

        trained = base._train_or_reuse(
            session,
            settings,
            storage,
            audit,
            actor,
            Fingerprint(scan.sha256),
            config,
            dataset_manifest,
            mapping_manifest,
            mapping_hash,
            imported,
            args.force_retrain,
        )
        summary.update(
            {
                "model_version": trained["model"].version,
                "dataset_manifest_hash": dataset_manifest["content_hash"],
                "model_reused": trained["reused"],
                "training": trained["training"],
                "dataset_items_inserted": trained["dataset_items_inserted"],
            }
        )
        _write_report(args, summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _write_report(args: argparse.Namespace, summary: dict[str, Any]) -> None:
    target = Path(args.report).expanduser() if args.report else (
        PROJECT_ROOT / "var" / "library_v2" / "import-report.json"
    )
    base._write_json_atomic(target, summary)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except base.ImportFailure as exc:
        print(f"花砖库 v2 导入失败：{exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("花砖库 v2 导入已取消。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001 —— 顶层兜底，只输出稳定中文信息
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None)
        if isinstance(code, str) and isinstance(message, str):
            print(f"花砖库 v2 导入失败[{code}]：{message}", file=sys.stderr)
        else:
            print(f"花砖库 v2 导入失败：{type(exc).__name__}（详细信息已隐藏）", file=sys.stderr)
        sys.exit(1)