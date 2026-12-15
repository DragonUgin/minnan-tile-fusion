#!/usr/bin/env python3
"""幂等导入真实花砖参考库，并训练/发布真实参考库模型（离线脚本）。

只读取原始素材库，不写回；数据库写入与模型发布全部复用既有服务。
运行示例：

    .\\.venv\\Scripts\\python.exe scripts\\import_reference_library.py ^
        --database-url sqlite:///./var/db/demo.db
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import uuid4

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

DEFAULT_LIBRARY = Path(
    r"C:\Users\欣宇\Desktop\华为ICT 张哲贤队\花砖库_编号版_20261119\花砖库_编号版_20261119"
)
LIBRARY_ID = "花砖库_编号版_20261119"
CAPTURE_BATCH_ID = "library-20261119"
MAPPING_SCHEMA_VERSION = "tile-real-mapping/v1"
EXPECTED_PATTERNS = 141
EXPECTED_REFERENCE_PATTERNS = 141
EXPECTED_PNG = 197
EXPECTED_JPG = 9
EXPECTED_IMAGES = 206
EXPECTED_INDEX_ROWS = 206
EXPECTED_PATTERNS_WITH_PNG = 133
EXPECTED_PATTERNS_WITH_JPG = 9
EXPECTED_JPG_ONLY_PATTERNS = 8
EXPECTED_JPG_ONLY_KUANS = ("084", "085", "086", "120", "124", "126", "159", "161")
ACCEPTED_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}
FORCED_REFERENCE_IMAGES = {"108": "款108/108-1-103-00-1.png"}
CATALOG_HEADERS = ("款", "张数", "配色", "出现地点", "档号示例", "代表图")
INDEX_HEADERS = (
    "新文件",
    "档号",
    "款",
    "色",
    "地",
    "位",
    "角",
    "地点名",
    "原文件名",
    "原相对路径",
    "备注",
)
REFERENCE_RULES = (
    "physical_tile_id 不得跨 split",
    "capture_batch_id 不得跨 split",
    "unknown 类不得进入 train，且不得与已知类重叠",
)


class ImportFailure(Exception):
    """可安全展示给命令行用户的稳定中文错误。"""


@dataclass(frozen=True)
class CatalogEntry:
    kuan: str
    count: int
    colors: list[str]
    sites: list[str]
    representative: str


@dataclass(frozen=True)
class LibraryImage:
    relative_path: str
    archive_no: str
    kuan: str
    color: str
    site_code: str
    spot_code: str
    corner_code: str
    site_name: str
    original_filename: str
    original_relative_path: str
    remark: str
    format_label: str
    sha256: str
    byte_size: int


@dataclass(frozen=True)
class LibraryScan:
    root: Path
    images: list[LibraryImage]
    catalog: dict[str, CatalogEntry]
    reference_paths: dict[str, str]
    sha256: str
    stats: dict[str, int]
    catalog_sha256: str
    index_sha256: str
    png_images: int
    jpg_images: int
    patterns_with_png: int
    patterns_with_jpg: int
    jpg_only_patterns: list[str]


def _fail(message: str) -> None:
    raise ImportFailure(message)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--library",
        default=os.environ.get("REFERENCE_LIBRARY_PATH", str(DEFAULT_LIBRARY)),
        help="花砖参考库根目录（只读）",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="目标数据库 URL；未指定时读取 Settings（APP_DATABASE_URL 优先）",
    )
    parser.add_argument(
        "--force-retrain", action="store_true", help="忽略可复用的真实模型并重新训练"
    )
    parser.add_argument("--skip-model", action="store_true", help="仅导入参考库，不训练模型")
    return parser.parse_args()


def _subprocess_environment() -> dict[str, str]:
    environment = os.environ.copy()
    backend = str(PROJECT_ROOT / "backend")
    existing = environment.get("PYTHONPATH")
    environment["PYTHONPATH"] = backend + os.pathsep + existing if existing else backend
    return environment


def _run_migrations() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "backend/alembic.ini",
            "upgrade",
            "head",
        ],
        cwd=PROJECT_ROOT,
        env=_subprocess_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        _fail(f"Alembic 迁移失败（退出码 {result.returncode}），详细输出已隐藏")


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(chunk)
            digest.update(chunk)
    return digest.hexdigest(), size


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with temporary.open("wb") as stream:
        stream.write(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        )
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def _read_csv(path: Path, required: tuple[str, ...], label: str) -> list[dict[str, str]]:
    if not path.is_file():
        _fail(f"参考库缺少 {label}：{path.name}")
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ImportFailure(f"无法读取 {label}（{path.name}）") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""), dialect="excel", strict=True)
    fieldnames = reader.fieldnames or []
    missing = [name for name in required if name not in fieldnames]
    if missing:
        _fail(f"{label} 缺少必需表头：{','.join(missing)}")
    try:
        rows = list(reader)
    except csv.Error as exc:
        raise ImportFailure(f"{label} 格式无效") from exc
    for row in rows:
        if None in row or any(value is None for value in row.values()):
            _fail(f"{label} 存在列数不一致的行")
    return [{key: (value or "").strip() for key, value in row.items()} for row in rows]


def _normalize_relative(value: str) -> str:
    text = (value or "").strip().replace("\\", "/")
    path = PurePosixPath(text)
    if (
        not text
        or path.is_absolute()
        or any(part in {"", ".", ".."} for part in path.parts)
        or ":" in text
    ):
        _fail("索引中的相对路径非法（禁止绝对路径、盘符或 .. 片段）")
    return "/".join(path.parts)


def _positive_int(value: str, label: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise ImportFailure(f"{label} 必须为整数") from exc
    if number <= 0:
        _fail(f"{label} 必须为正整数")
    return number


def _split_multi(value: str) -> list[str]:
    return [part for part in re.split(r"[、,;/\s]+", value) if part]


def _collect_library(library: str | Path) -> LibraryScan:
    root = Path(library).expanduser().resolve()
    if not root.is_dir():
        _fail("参考库目录不存在或不可读")
    catalog_path = root / "_款清单.csv"
    index_path = root / "_索引.csv"

    catalog_rows = _read_csv(catalog_path, CATALOG_HEADERS, "_款清单.csv")
    index_rows = _read_csv(index_path, INDEX_HEADERS, "_索引.csv")
    if len(catalog_rows) != EXPECTED_PATTERNS:
        _fail(f"_款清单.csv 款数应为 {EXPECTED_PATTERNS}，实际为 {len(catalog_rows)}")
    if len(index_rows) != EXPECTED_INDEX_ROWS:
        _fail(f"_索引.csv 行数应为 {EXPECTED_INDEX_ROWS}，实际为 {len(index_rows)}")

    catalog: dict[str, CatalogEntry] = {}
    for row in catalog_rows:
        kuan = row["款"]
        if not kuan or kuan in catalog:
            _fail("_款清单.csv 存在空款号或重复款号")
        catalog[kuan] = CatalogEntry(
            kuan=kuan,
            count=_positive_int(row["张数"], "款清单张数"),
            colors=_split_multi(row["配色"]),
            sites=_split_multi(row["出现地点"]),
            representative=_normalize_relative(row["代表图"]) if row["代表图"] else "",
        )

    indexed_rows: list[tuple[dict[str, str], str, str]] = []
    for row in index_rows:
        relative = _normalize_relative(row["新文件"])
        suffix = PurePosixPath(relative).suffix.casefold()
        if suffix not in ACCEPTED_IMAGE_SUFFIXES:
            _fail(f"_索引.csv 存在不支持的图像后缀：{suffix or '无后缀'}")
        indexed_rows.append((row, relative, suffix))
    png_rows = [item for item in indexed_rows if item[2] == ".png"]
    jpg_rows = [item for item in indexed_rows if item[2] in {".jpg", ".jpeg"}]
    if len(png_rows) != EXPECTED_PNG:
        _fail(f"_索引.csv 中 PNG 应为 {EXPECTED_PNG} 行，实际为 {len(png_rows)}")
    if len(jpg_rows) != EXPECTED_JPG:
        _fail(f"_索引.csv 中 JPG 应为 {EXPECTED_JPG} 行，实际为 {len(jpg_rows)}")
    if len(indexed_rows) != EXPECTED_IMAGES:
        _fail(f"_索引.csv 中图像应为 {EXPECTED_IMAGES} 行，实际为 {len(indexed_rows)}")

    images: list[LibraryImage] = []
    by_kuan: dict[str, list[str]] = {}
    by_kuan_png: dict[str, list[str]] = {}
    by_kuan_jpg: dict[str, list[str]] = {}
    for row, relative, suffix in indexed_rows:
        archive_no = row["档号"]
        kuan = row["款"]
        if len(archive_no) < 3 or archive_no[:3] != kuan:
            _fail("索引档号前 3 位与款号不一致")
        if kuan not in catalog:
            _fail("索引中存在款清单未收录的款号")
        path = root.joinpath(*PurePosixPath(relative).parts)
        if not path.is_file() or path.is_symlink():
            _fail(f"参考库缺少索引中的图像文件：{relative}")
        sha256, byte_size = _sha256_file(path)
        format_label = "PNG" if suffix == ".png" else "JPEG"
        images.append(
            LibraryImage(
                relative_path=relative,
                archive_no=archive_no,
                kuan=kuan,
                color=row["色"],
                site_code=row["地"],
                spot_code=row["位"],
                corner_code=row["角"],
                site_name=row["地点名"],
                original_filename=row["原文件名"],
                original_relative_path=row["原相对路径"],
                remark=row["备注"],
                format_label=format_label,
                sha256=sha256,
                byte_size=byte_size,
            )
        )
        by_kuan.setdefault(kuan, []).append(relative)
        if format_label == "PNG":
            by_kuan_png.setdefault(kuan, []).append(relative)
        else:
            by_kuan_jpg.setdefault(kuan, []).append(relative)

    missing_patterns = sorted(set(catalog) - set(by_kuan))
    if missing_patterns:
        _fail("以下款在参考库中没有任何可用图像，禁止缺少参考图：" + ",".join(missing_patterns))
    patterns_with_png = len(by_kuan_png)
    patterns_with_jpg = len(by_kuan_jpg)
    jpg_only_patterns = sorted(set(by_kuan_jpg) - set(by_kuan_png))

    all_paths = {image.relative_path for image in images}

    reference_paths: dict[str, str] = {}
    for kuan, entry in catalog.items():
        candidates = sorted(by_kuan[kuan])
        png_candidates = sorted(by_kuan_png.get(kuan, []))
        jpg_candidates = sorted(by_kuan_jpg.get(kuan, []))
        forced = FORCED_REFERENCE_IMAGES.get(kuan)
        if forced is not None:
            if forced not in candidates:
                _fail(f"款 {kuan} 的强制参考图不在可用图像中")
            representative = forced
        elif entry.representative and entry.representative in png_candidates:
            representative = entry.representative
        elif png_candidates:
            representative = png_candidates[0]
        elif entry.representative and entry.representative in jpg_candidates:
            representative = entry.representative
        elif jpg_candidates:
            representative = jpg_candidates[0]
        else:
            _fail(f"款 {kuan} 无法确定可展示参考图")
        reference_paths[kuan] = representative

    if reference_paths.get("108") != FORCED_REFERENCE_IMAGES["108"]:
        _fail("款 108 代表图必须为 108-1-103-00-1.png（B）")
    if "款108/108-1-018-00-0.png" not in all_paths:
        _fail("款 108 的 A 图未在索引中，禁止继续")
    if reference_paths.get("087") != "款087/087-1-102-00-1.png":
        _fail("款 087 有 PNG 时代表图不得被 JPG 替换")

    if patterns_with_png != EXPECTED_PATTERNS_WITH_PNG:
        _fail(f"含 PNG 的款数应为 {EXPECTED_PATTERNS_WITH_PNG}，实际为 {patterns_with_png}")
    if patterns_with_jpg != EXPECTED_PATTERNS_WITH_JPG:
        _fail(f"含 JPG 的款数应为 {EXPECTED_PATTERNS_WITH_JPG}，实际为 {patterns_with_jpg}")
    if len(jpg_only_patterns) != EXPECTED_JPG_ONLY_PATTERNS:
        _fail(
            f"仅含 JPG 的款数应为 {EXPECTED_JPG_ONLY_PATTERNS}，实际为 {len(jpg_only_patterns)}"
        )
    if tuple(jpg_only_patterns) != EXPECTED_JPG_ONLY_KUANS:
        _fail("仅含 JPG 的款号与预期不一致：" + ",".join(jpg_only_patterns))
    if len(reference_paths) != EXPECTED_REFERENCE_PATTERNS:
        _fail(
            f"有参考图的款数应为 {EXPECTED_REFERENCE_PATTERNS}，实际为 {len(reference_paths)}"
        )
    for kuan, relative in reference_paths.items():
        if relative not in all_paths:
            _fail(f"款 {kuan} 的参考图不在索引图像中")

    fingerprint = [
        {
            "relative_path": image.relative_path,
            "sha256": image.sha256,
            "byte_size": image.byte_size,
        }
        for image in sorted(images, key=lambda item: item.relative_path)
    ]
    stats = {
        "patterns": len(catalog),
        "images": len(images),
        "bytes": sum(image.byte_size for image in images),
        "png_images": len(png_rows),
        "jpg_images": len(jpg_rows),
        "patterns_with_reference": len(reference_paths),
        "patterns_with_png": patterns_with_png,
        "patterns_with_jpg": patterns_with_jpg,
        "jpg_only_patterns": len(jpg_only_patterns),
    }
    if stats["patterns"] != EXPECTED_PATTERNS or stats["images"] != EXPECTED_IMAGES:
        _fail("参考库统计与断言不一致")
    if stats["png_images"] != EXPECTED_PNG or stats["jpg_images"] != EXPECTED_JPG:
        _fail("参考库图像格式统计与断言不一致")
    if stats["bytes"] <= 0:
        _fail("参考库字节统计异常")
    return LibraryScan(
        root=root,
        images=images,
        catalog=catalog,
        reference_paths=reference_paths,
        sha256=_sha256_bytes(_canonical_bytes(fingerprint)),
        stats=stats,
        catalog_sha256=_sha256_file(catalog_path)[0],
        index_sha256=_sha256_file(index_path)[0],
        png_images=len(png_rows),
        jpg_images=len(jpg_rows),
        patterns_with_png=patterns_with_png,
        patterns_with_jpg=patterns_with_jpg,
        jpg_only_patterns=jpg_only_patterns,
    )


def _validate_images_decodable(scan: LibraryScan, storage: Any) -> None:
    """在写库前对每张图像执行真实解码与安全校验，防止损坏或伪装格式入库。"""
    for image in sorted(scan.images, key=lambda item: item.relative_path):
        path = scan.root.joinpath(*PurePosixPath(image.relative_path).parts)
        try:
            data = path.read_bytes()
        except OSError as exc:
            raise ImportFailure(f"无法读取参考图像：{image.relative_path}") from exc
        if len(data) != image.byte_size:
            _fail(f"参考图像字节数在解码校验时发生变化：{image.relative_path}")
        if _sha256_bytes(data) != image.sha256:
            _fail(f"参考图像哈希在解码校验时发生变化：{image.relative_path}")
        try:
            inspected = storage.inspect_image(data)
        except Exception as exc:  # 解码层异常转为稳定中文提示
            raise ImportFailure(f"参考图像无法通过安全解码校验：{image.relative_path}") from exc
        if inspected.sha256 != image.sha256 or inspected.byte_size != image.byte_size:
            _fail(f"安全解码返回的图像指纹与扫描结果不一致：{image.relative_path}")
        if inspected.detected_format not in {"PNG", "JPEG"}:
            _fail(f"参考图像格式不在允许范围内：{image.relative_path}")


def _description_for(kuan: str, scan: LibraryScan) -> str:
    entry = scan.catalog[kuan]
    sites = sorted(
        {
            image.site_name
            for image in scan.images
            if image.kuan == kuan and image.site_name
        }
    )
    site_text = "、".join(sites) if sites else "未标注"
    return f"张数={entry.count}；配色={len(entry.colors)}；地点={site_text}"


def _governance(image: LibraryImage, is_reference: bool) -> dict[str, Any]:
    return {
        "library_id": LIBRARY_ID,
        "kuan": image.kuan,
        "color": image.color,
        "site_code": image.site_code,
        "spot_code": image.spot_code,
        "corner_code": image.corner_code,
        "site_name": image.site_name,
        "original_filename": image.original_filename,
        "original_relative_path": image.original_relative_path,
        "remark": image.remark,
        "archive_no": image.archive_no,
        "reference_image": is_reference,
    }


def _select_actor(session: Any) -> Any:
    from app.models import User
    from sqlalchemy import select

    with session.begin():
        admins = list(
            session.scalars(
                select(User)
                .where(User.role == "admin", User.status == "active")
                .order_by(User.created_at, User.id)
            ).all()
        )
    if not admins:
        _fail("数据库中没有启用的 admin 账号，脚本不会创建或修改账号")
    for preferred in ("root", "manager1", "admin"):
        for user in admins:
            if user.username.casefold() == preferred:
                return user
    return admins[0]


def _find_import_asset(session: Any, image: LibraryImage) -> Any:
    from app.models import Asset
    from sqlalchemy import select

    candidates = session.scalars(
        select(Asset)
        .where(
            Asset.sha256 == image.sha256,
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


def _import_library(
    session: Any, storage: Any, audit: Any, actor: Any, scan: LibraryScan
) -> dict[str, Any]:
    from app.core.security import utc_now
    from app.models import Asset, Pattern, Sample, SamplePattern
    from app.services.assets import AssetService
    from sqlalchemy import select

    now = utc_now()
    assets_service = AssetService()
    pattern_by_code: dict[str, Any] = {}
    asset_by_sample: dict[str, Any] = {}
    records: list[Any] = []
    item_dicts: list[dict[str, Any]] = []
    counts = {
        "patterns_created": 0,
        "patterns_reused": 0,
        "samples_created": 0,
        "samples_reused": 0,
        "assets_created": 0,
        "assets_reused": 0,
        "links_created": 0,
        "links_revived": 0,
    }

    from app.algorithms.dataset import SampleRecord

    with session.begin():
        # 只读查询：已有参考图的款集合，保证重复执行时不改写旧样本 governance。
        existing_reference_kuans: set[str] = set()
        governance_rows = session.scalars(
            select(Sample.governance_json).where(
                Sample.source == "import",
                Sample.data_origin == "real",
                Sample.deleted_at.is_(None),
            )
        ).all()
        for governance in governance_rows:
            if not isinstance(governance, dict):
                continue
            if governance.get("reference_image") is not True:
                continue
            existing_kuan = str(governance.get("kuan") or "")
            if existing_kuan:
                existing_reference_kuans.add(existing_kuan)

        for kuan in sorted(scan.catalog):
            description = _description_for(kuan, scan)
            pattern = session.scalar(select(Pattern).where(Pattern.code == kuan))
            if pattern is None:
                pattern = Pattern(
                    code=kuan,
                    name=f"闽南花砖·款{kuan}",
                    description=description,
                    status="active",
                )
                session.add(pattern)
                session.flush()
                counts["patterns_created"] += 1
            else:
                if pattern.deleted_at is not None:
                    _fail(f"款 {kuan} 对应图案已删除，拒绝复用历史删除记录")
                if not (pattern.name or "").strip():
                    pattern.name = f"闽南花砖·款{kuan}"
                if not (pattern.description or "").strip():
                    pattern.description = description
                if pattern.status != "active":
                    pattern.status = "active"
                counts["patterns_reused"] += 1
            pattern_by_code[kuan] = pattern

        for image in scan.images:
            sample = session.scalar(
                select(Sample).where(
                    Sample.source == "import",
                    Sample.data_origin == "real",
                    Sample.relative_path == image.relative_path,
                    Sample.deleted_at.is_(None),
                )
            )
            if sample is None:
                is_reference = (
                    scan.reference_paths.get(image.kuan) == image.relative_path
                    and image.kuan not in existing_reference_kuans
                )
                asset = _find_import_asset(session, image)
                if asset is None:
                    path = scan.root.joinpath(*PurePosixPath(image.relative_path).parts)
                    data = path.read_bytes()
                    if _sha256_bytes(data) != image.sha256:
                        _fail(f"训练前读取的图像哈希与扫描结果不一致：{image.relative_path}")
                    stored = storage.store_image(
                        io.BytesIO(data), PurePosixPath(image.relative_path).name, "original"
                    )
                    if stored.sha256 != image.sha256:
                        _fail(f"受控资产哈希与原始图像不一致：{image.relative_path}")
                    asset = assets_service.create_image(session, actor, stored, "original")
                    asset.metadata_json = {
                        **(stored.metadata or {}),
                        "reference_library": LIBRARY_ID,
                        "relative_path": image.relative_path,
                        "original_filename": stored.original_filename,
                    }
                    session.flush()
                    counts["assets_created"] += 1
                else:
                    counts["assets_reused"] += 1
                sample = Sample(
                    asset_id=asset.id,
                    source="import",
                    data_origin="real",
                    physical_tile_id=image.archive_no,
                    capture_batch_id=CAPTURE_BATCH_ID,
                    variant="normal",
                    split="train",
                    relative_path=image.relative_path,
                    sha256=image.sha256,
                    label_status="confirmed",
                    training_eligible=True,
                    confirmed_by=actor.id,
                    confirmed_at=now,
                    governance_json=_governance(image, is_reference),
                )
                session.add(sample)
                session.flush()
                counts["samples_created"] += 1
            else:
                asset = session.get(Asset, sample.asset_id)
                if asset is None or asset.sha256 != image.sha256:
                    _fail(f"已有参考样本的资产哈希不一致：{image.relative_path}")
                counts["samples_reused"] += 1
            asset_by_sample[sample.id] = asset

            pattern = pattern_by_code[image.kuan]
            link = session.get(SamplePattern, (sample.id, pattern.id, "primary"))
            if link is None:
                session.add(
                    SamplePattern(
                        sample_id=sample.id,
                        pattern_id=pattern.id,
                        label_role="primary",
                        mapping_source="library-import",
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
                link.mapping_source = "library-import"
                link.confirmation_status = "confirmed"
                link.confirmed_by = actor.id
                link.confirmed_at = now

            records.append(
                SampleRecord(
                    sample_id=sample.id,
                    pattern_id=image.kuan,
                    physical_tile_id=image.archive_no,
                    capture_batch_id=CAPTURE_BATCH_ID,
                    split="train",
                    variant="normal",
                    data_origin="real",
                    sha256=image.sha256,
                    is_unknown=False,
                )
            )
            item_dicts.append(
                {
                    "sample_id": sample.id,
                    "pattern_id": image.kuan,
                    "physical_tile_id": image.archive_no,
                    "capture_batch_id": CAPTURE_BATCH_ID,
                    "split": "train",
                    "source": "import",
                    "sha256": image.sha256,
                    "relative_path": image.relative_path,
                    "variant": "normal",
                    "is_unknown": False,
                }
            )

        audit.record(
            session,
            actor,
            "reference_library.import",
            "reference_library",
            None,
            details={
                "library_sha256": scan.sha256,
                "catalog_sha256": scan.catalog_sha256,
                "index_sha256": scan.index_sha256,
                "patterns": scan.stats["patterns"],
                "images": scan.stats["images"],
                "png_images": scan.png_images,
                "jpg_images": scan.jpg_images,
                "bytes": scan.stats["bytes"],
                "patterns_with_reference": scan.stats["patterns_with_reference"],
                "patterns_with_png": scan.patterns_with_png,
                "patterns_with_jpg": scan.patterns_with_jpg,
                "jpg_only_patterns": list(scan.jpg_only_patterns),
                "stats": dict(scan.stats),
                "counts": dict(counts),
            },
        )

    return {
        "counts": counts,
        "patterns": pattern_by_code,
        "assets": asset_by_sample,
        "records": records,
        "items": item_dicts,
    }


def _build_mapping_manifest(
    scan: LibraryScan, actor: Any, imported: dict[str, Any]
) -> dict[str, Any]:
    from app.algorithms.dataset import check_isolation

    conflicts = check_isolation(imported["records"])
    if conflicts:
        _fail("参考库导入后隔离检查未通过：" + json.dumps(conflicts, ensure_ascii=False))
    confirmed_at = datetime.now(timezone.utc).isoformat()
    return {
        "schema_version": MAPPING_SCHEMA_VERSION,
        "data_origin": "real",
        "confirmed": True,
        "confirmed_by": actor.username,
        "confirmed_at": confirmed_at,
        "library": {
            "path": str(scan.root),
            "sha256": scan.sha256,
            "stats": dict(scan.stats),
        },
        "coverage": {
            "patterns_total": scan.stats["patterns"],
            "patterns_with_reference": scan.stats["patterns_with_reference"],
            "patterns_with_png": scan.patterns_with_png,
            "patterns_with_jpg": scan.patterns_with_jpg,
            "jpg_only_patterns": list(scan.jpg_only_patterns),
            "images_total": scan.stats["images"],
            "png_images": scan.png_images,
            "jpg_images": scan.jpg_images,
        },
        "items": imported["items"],
        "isolation": {
            "checked": True,
            "passed": True,
            "rules": list(REFERENCE_RULES),
            "conflicts": [],
        },
        "source_indexes": {
            "catalog": {"filename": "_款清单.csv", "sha256": scan.catalog_sha256},
            "index": {"filename": "_索引.csv", "sha256": scan.index_sha256},
        },
        "excluded": [],
        "note": "JPG 图像已全部纳入真实训练样本，并参与参考图候选选择，不再排除。",
    }


def _latest_published_config(session: Any) -> Any:
    from app.models import ConfigVersion
    from sqlalchemy import select

    with session.begin():
        record = session.scalar(
            select(ConfigVersion)
            .where(ConfigVersion.status == "published")
            .order_by(ConfigVersion.created_at.desc(), ConfigVersion.id.desc())
        )
    if record is None:
        _fail("数据库中没有已发布的 AlgorithmConfig，无法训练真实模型")
    return record


def _operation_key(action: str, *parts: str) -> str:
    digest = hashlib.sha256("\0".join(parts).encode("utf-8")).hexdigest()[:24]
    return f"reference-library:{action}:{digest}"


def _assert_real_manifest(
    manifest: dict[str, Any],
    *,
    version: str,
    dataset_hash: str,
    mapping_hash: str,
    evaluation_warning: str,
    used_samples: int,
) -> None:
    if manifest.get("model_version") != version:
        _fail("真实模型 manifest 版本与请求不一致")
    if manifest.get("data_origin") != "real":
        _fail("真实模型 manifest 的 data_origin 必须为 real")
    if manifest.get("synthetic_warning") is not None:
        _fail("真实模型 manifest 的 synthetic_warning 必须为 null")
    if manifest.get("evaluation_warning") != evaluation_warning:
        _fail("真实模型 manifest 缺少正确的参考库评估警告")
    if manifest.get("dataset_manifest_hash") != dataset_hash:
        _fail("真实模型 manifest 的数据集哈希不一致")
    real_mapping = manifest.get("real_mapping")
    if not isinstance(real_mapping, dict) or real_mapping.get("mapping_manifest_hash") != mapping_hash:
        _fail("真实模型 manifest 的映射哈希不一致")
    training = manifest.get("training") or {}
    if not isinstance(training, dict) or int(training.get("n_train_samples_used", 0)) <= 0:
        _fail("真实模型 manifest 缺少实际使用样本统计")
    if int(training.get("n_train_samples_used", 0)) > used_samples:
        _fail("真实模型实际使用样本数超过导入样本数")


def _ensure_dataset_items(
    session: Any,
    model_id: str,
    items: list[dict[str, Any]],
    patterns: dict[str, Any],
    assets: dict[str, Any],
) -> int:
    from app.models import ModelDatasetItem, ModelVersion
    from sqlalchemy import select

    inserted = 0
    session.commit()
    with session.begin():
        model = session.get(ModelVersion, model_id)
        if model is None:
            _fail("无法读取刚导入的真实模型记录")
        if not model.dataset_manifest_hash:
            _fail("真实模型缺少数据集 manifest 哈希")
        existing = set(
            session.scalars(
                select(ModelDatasetItem.sample_id).where(
                    ModelDatasetItem.model_version_id == model.id
                )
            ).all()
        )
        for item in items:
            if item["sample_id"] in existing:
                continue
            pattern = patterns.get(item["pattern_id"])
            asset = assets.get(item["sample_id"])
            if pattern is None or asset is None:
                _fail("模型数据集条目缺少图案或资产引用")
            session.add(
                ModelDatasetItem(
                    model_version_id=model.id,
                    sample_id=item["sample_id"],
                    split=item["split"],
                    sample_sha256=item["sha256"],
                    asset_sha256=asset.sha256,
                    primary_pattern_id=pattern.id,
                    physical_tile_id=item["physical_tile_id"],
                    capture_batch_id=item["capture_batch_id"],
                    variant=item["variant"],
                    dataset_manifest_hash=model.dataset_manifest_hash,
                    source_confirmation_action_id=None,
                )
            )
            inserted += 1
    return inserted


def _train_or_reuse(
    session: Any,
    settings: Any,
    storage: Any,
    audit: Any,
    actor: Any,
    scan: LibraryScan,
    config: Any,
    dataset_manifest: dict[str, Any],
    mapping_manifest: dict[str, Any],
    mapping_manifest_hash: str,
    imported: dict[str, Any],
    force_retrain: bool,
) -> dict[str, Any]:
    from app.algorithms.builder import build_model
    from app.algorithms.dto import REAL_REFERENCE_EVALUATION_WARNING
    from app.algorithms.recognizer import seed_everything
    from app.models import ModelVersion
    from app.services.idempotency import IdempotencyService
    from app.services.model_gateway import ModelBuildInput
    from app.services.models import ModelService
    from sqlalchemy import select

    models = ModelService(
        settings, storage, AssetServiceProxy(), audit, IdempotencyService(settings, audit)
    )
    dataset_hash = str(dataset_manifest["content_hash"])
    with session.begin():
        existing = session.scalar(
            select(ModelVersion)
            .where(
                ModelVersion.data_origin == "real",
                ModelVersion.dataset_manifest_hash == dataset_hash,
                ModelVersion.status.in_(("draft", "validated", "published")),
            )
            .order_by(ModelVersion.created_at.desc(), ModelVersion.id.desc())
        )

    dataset_items_inserted = 0
    training_stats = {"used": len(imported["items"]), "excluded": 0}
    if existing is not None and not force_retrain:
        version = existing.version
        artifact = existing.artifact_manifest_json or {}
        stored_manifest = artifact.get("manifest") if isinstance(artifact, dict) else None
        if not isinstance(stored_manifest, dict):
            _fail("可复用真实模型缺少完整 manifest 快照")
        real_mapping = stored_manifest.get("real_mapping") or {}
        _assert_real_manifest(
            stored_manifest,
            version=version,
            dataset_hash=dataset_hash,
            mapping_hash=str(real_mapping.get("mapping_manifest_hash") or ""),
            evaluation_warning=REAL_REFERENCE_EVALUATION_WARNING,
            used_samples=len(imported["items"]),
        )
        training_stats = {
            "used": int(stored_manifest.get("training", {}).get("n_train_samples_used", 0)),
            "excluded": len(stored_manifest.get("training", {}).get("excluded", []) or []),
        }
        if existing.status == "draft":
            models.validate(
                session, actor, existing.id, _operation_key("model-validate", version, dataset_hash)
            )
        if existing.status in {"draft", "validated"}:
            models.publish(
                session, actor, existing.id, _operation_key("model-publish", version, dataset_hash)
            )
        model = session.get(ModelVersion, existing.id)
        if model is None:
            _fail("无法读取可复用真实模型")
        if model.status == "published" and not model.is_current:
            session.commit()
            models.rollback(
                session,
                actor,
                model.id,
                _operation_key("model-rollback", version, dataset_hash),
            )
        model = session.get(ModelVersion, existing.id)
        if model is None or model.status != "published" or not model.is_current:
            _fail("复用真实模型未能进入 published 且 current 状态")
        dataset_items_inserted = _ensure_dataset_items(
            session, model.id, imported["items"], imported["patterns"], imported["assets"]
        )
        return {
            "model": model,
            "reused": True,
            "dataset_items_inserted": dataset_items_inserted,
            "training": training_stats,
        }

    version = (
        f"real-library-{scan.sha256[:12]}-"
        f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{uuid4().hex[:8]}"
    )
    token = uuid4().hex
    package_dir = (
        PROJECT_ROOT / "var" / "reference-library" / "staging" / token / version
    )
    package_dir.parent.mkdir(parents=True, exist_ok=True)
    seed_everything(config.vocabulary.seed)

    storage_keys = {
        sample_id: asset.storage_key for sample_id, asset in imported["assets"].items()
    }

    def load_sample_asset(sample_id: str) -> bytes:
        key = storage_keys.get(sample_id)
        if key is None:
            _fail("训练样本缺少受控资产存储键")
        return storage.read_bytes(key, settings.max_upload_bytes)

    output = build_model(
        ModelBuildInput(
            model_id=str(uuid4()),
            version=version,
            config=config.to_dict(),
            dataset_manifest=dataset_manifest,
            seed={"seed": config.vocabulary.seed},
            load_sample_asset=load_sample_asset,
            mapping_manifest=mapping_manifest,
            allow_real=True,
        ),
        package_dir,
    )

    _assert_real_manifest(
        output.manifest,
        version=version,
        dataset_hash=dataset_hash,
        mapping_hash=mapping_manifest_hash,
        evaluation_warning=REAL_REFERENCE_EVALUATION_WARNING,
        used_samples=len(imported["items"]),
    )
    training_stats = {
        "used": int(output.manifest.get("training", {}).get("n_train_samples_used", 0)),
        "excluded": len(output.manifest.get("training", {}).get("excluded", []) or []),
    }

    manifest_path = package_dir / "manifest.json"
    arrays_path = package_dir / "arrays.npz"
    if not manifest_path.is_file() or not arrays_path.is_file():
        _fail("训练输出缺少 manifest.json 或 arrays.npz")
    with manifest_path.open("rb") as manifest_stream, arrays_path.open("rb") as artifact_stream:
        result = models.import_package(
            session,
            actor,
            manifest_stream,
            artifact_stream,
            "arrays.npz",
            _operation_key("model-import", version, dataset_hash),
        )
    model_id = str(result.data.get("id") or "")
    if not model_id:
        _fail("模型导入未返回模型记录 ID")
    models.validate(
        session, actor, model_id, _operation_key("model-validate", model_id, dataset_hash)
    )
    models.publish(
        session, actor, model_id, _operation_key("model-publish", model_id, dataset_hash)
    )
    model = session.get(ModelVersion, model_id)
    if model is None or model.status != "published" or not model.is_current:
        _fail("真实模型未进入 published 且 current 状态")
    dataset_items_inserted = _ensure_dataset_items(
        session, model.id, imported["items"], imported["patterns"], imported["assets"]
    )
    return {
        "model": model,
        "reused": False,
        "dataset_items_inserted": dataset_items_inserted,
        "training": training_stats,
    }


class AssetServiceProxy:
    """延迟构造 AssetService，避免脚本导入期依赖 FastAPI 应用装配。"""

    def __init__(self) -> None:
        from app.services.assets import AssetService

        self._service = AssetService()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._service, name)


def main() -> int:
    args = _parse_args()
    if args.database_url:
        os.environ["APP_DATABASE_URL"] = args.database_url
    _run_migrations()

    from app.algorithms.config import AlgorithmConfig
    from app.algorithms.dataset import build_dataset_manifest
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.services.audit import AuditService
    from app.storage.local import LocalStorage

    scan = _collect_library(args.library)
    settings = get_settings()
    storage = LocalStorage(settings)
    _validate_images_decodable(scan, storage)
    audit = AuditService()

    with SessionLocal() as session:
        actor = _select_actor(session)
        imported = _import_library(session, storage, audit, actor, scan)
        mapping_manifest = _build_mapping_manifest(scan, actor, imported)
        mapping_manifest_hash = _hash_of(mapping_manifest)
        mapping_dir = PROJECT_ROOT / "var" / "reference-library" / scan.sha256[:12]
        mapping_path = mapping_dir / "mapping-manifest.json"
        _write_json_atomic(mapping_path, mapping_manifest)

        summary: dict[str, Any] = {
            "library_sha256": scan.sha256,
            "patterns": scan.stats["patterns"],
            "images": scan.stats["images"],
            "png_images": scan.png_images,
            "jpg_images": scan.jpg_images,
            "bytes": scan.stats["bytes"],
            "patterns_with_reference": scan.stats["patterns_with_reference"],
            "patterns_with_png": scan.patterns_with_png,
            "patterns_with_jpg": scan.patterns_with_jpg,
            "jpg_only_patterns": list(scan.jpg_only_patterns),
            "counts": imported["counts"],
            "model_version": None,
            "dataset_manifest_hash": None,
            "mapping_manifest": str(mapping_path),
            "mapping_manifest_hash": mapping_manifest_hash,
            "training": {"used": len(imported["items"]), "excluded": 0},
            "model_reused": False,
            "dataset_items_inserted": 0,
        }
        if args.skip_model:
            print(json.dumps(summary, ensure_ascii=False, indent=2))
            return 0

        config_record = _latest_published_config(session)
        try:
            config = AlgorithmConfig.from_dict(config_record.config_json)
        except Exception as exc:  # 算法层异常转为稳定中文提示
            raise ImportFailure("已发布配置不是合法 AlgorithmConfig") from exc

        dataset_manifest = build_dataset_manifest(
            imported["records"], seed=config.vocabulary.seed
        )
        if dataset_manifest.get("data_origin") != "real":
            _fail("数据集 manifest 的 data_origin 必须为 real")
        if not dataset_manifest.get("isolation", {}).get("passed"):
            _fail("数据集 manifest 的隔离检查未通过")

        trained = _train_or_reuse(
            session,
            settings,
            storage,
            audit,
            actor,
            scan,
            config,
            dataset_manifest,
            mapping_manifest,
            mapping_manifest_hash,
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
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


def _hash_of(payload: dict[str, Any]) -> str:
    from app.algorithms.model_package import canonical_hash

    return canonical_hash(payload)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ImportFailure as exc:
        print(f"参考库导入失败：{exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("参考库导入已取消。", file=sys.stderr)
        sys.exit(130)
    except Exception as exc:  # noqa: BLE001 —— 顶层兜底，只输出稳定中文信息
        # 不打印完整堆栈，避免泄露绝对路径与实现细节
        code = getattr(exc, "code", None)
        message = getattr(exc, "message", None)
        if isinstance(code, str) and isinstance(message, str):
            print(f"参考库导入失败[{code}]：{message}", file=sys.stderr)
        else:
            print(
                f"参考库导入失败：{type(exc).__name__}（详细信息已隐藏）",
                file=sys.stderr,
            )
        sys.exit(1)