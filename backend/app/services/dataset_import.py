"""数据集热导入：zip / 文件夹 → 解压 → 按文件名解析款号 → 入库 → 重建通道B索引。

设计要点
--------
* **不重启即可用**：新样本先写库（通道A 下次识别即可作为候选参考图）；
  再把指纹追加到 ``vendor/index/extra_templates.npz``（通道B 自带的外挂库机制），
  最后调 ``tileid.engine.reload()``，下一张图立刻能检索到。
* **幂等**：按图片 sha256 去重；已存在的样本跳过，不重复入库。
* **可回滚**：外挂库单独一个文件，删掉 ``extra_templates.npz`` 就回到官方库。
* 款号解析优先级：``manifest.csv`` → 文件名 ``048-1_xxx.png`` → 目录 ``款048/色1``。

用法（命令行）::

    python scripts/import_dataset.py D:\\新花砖.zip --site 鼓浪屿-某某宅 --dry-run
    python scripts/import_dataset.py D:\\新花砖\\ --site 鼓浪屿-某某宅
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import shutil
import tempfile
import zipfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
CODE_RE = re.compile(r"^(\d{3})[-_ ]?(\d{1,2})(?:[-_ ]|$)")
DIR_RE = re.compile(r"款\s*(\d{3})\D+色\s*(\d{1,2})")


@dataclass
class ImportItem:
    path: Path
    code: str
    archive_no: str
    site_name: str
    is_reference: bool
    sha256: str = ""
    skipped: str = ""


@dataclass
class ImportReport:
    source: str
    found: int = 0
    imported: int = 0
    skipped_duplicate: int = 0
    skipped_unparsed: int = 0
    errors: list[str] = field(default_factory=list)
    new_patterns: list[str] = field(default_factory=list)
    index_added: int = 0
    index_reloaded: bool = False


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _parse_code(name: str, parents: list[str]) -> tuple[str, str] | None:
    """从文件名或上级目录解析 (款号色号, 档号)。"""
    m = CODE_RE.match(name)
    if m:
        code = f"{m.group(1)}-{m.group(2)}"
        return code, Path(name).stem
    for parent in parents:
        m = DIR_RE.search(parent)
        if m:
            return f"{m.group(1)}-{m.group(2)}", f"{m.group(1)}-{m.group(2)}-000-00-0"
    return None


def _iter_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
            yield p


def _prepare_source(source: Path, workdir: Path) -> tuple[Path, str]:
    """zip 解压到 workdir；文件夹直接返回。返回 (根目录, 来源描述)。"""
    if source.is_dir():
        return source, f"folder:{source}"
    if source.suffix.lower() != ".zip":
        raise ValueError(f"只支持 .zip 或文件夹：{source}")
    target = workdir / "unzipped"
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(source) as zf:
        for member in zf.infolist():
            name = member.filename
            if name.startswith("__MACOSX") or name.endswith("/"):
                continue
            dest = (target / name).resolve()
            if not str(dest).startswith(str(target.resolve())):
                raise ValueError(f"zip 内含越界路径：{name}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, open(dest, "wb") as fh:
                shutil.copyfileobj(src, fh)
    return target, f"zip:{source.name}"


def _load_manifest(root: Path) -> dict[str, dict[str, str]]:
    """读取 manifest.csv（列：filename,code,archive_no,site_name）。"""
    for cand in root.rglob("manifest.csv"):
        table: dict[str, dict[str, str]] = {}
        with open(cand, encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                key = (row.get("filename") or "").strip()
                if key:
                    table[key.lower()] = {k: (v or "").strip() for k, v in row.items() if k}
        if table:
            return table
    return {}


def import_dataset(
    source: str | Path,
    *,
    site_name: str = "",
    dry_run: bool = False,
    limit: int | None = None,
    batch_id: str | None = None,
    actor_username: str = "root",
) -> ImportReport:
    """执行导入：写库 + 写文件 + 追加通道B外挂模板 + 热重载索引。"""
    import time

    from sqlalchemy import select

    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models import Asset, Pattern, Sample, SamplePattern, User, new_uuid

    src = Path(source)
    report = ImportReport(source=str(src))
    settings = get_settings()
    storage = Path(settings.storage_root)
    originals = storage / "assets" / "original"
    originals.mkdir(parents=True, exist_ok=True)
    batch = batch_id or f"import-{time.strftime('%Y%m%d-%H%M%S')}"

    with tempfile.TemporaryDirectory(prefix="tile-import-") as tmp:
        root, desc = _prepare_source(src, Path(tmp))
        report.source = desc
        manifest = _load_manifest(root)

        with SessionLocal() as session:
            actor = session.scalar(select(User).where(User.username == actor_username))
            if actor is None:
                raise RuntimeError(f"导入账号不存在：{actor_username}")
            pattern_cache: dict[str, Pattern] = {}
            index_entries: list[tuple[str, str, bytes]] = []

            for path in _iter_files(root):
                report.found += 1
                if limit and (report.imported + report.skipped_duplicate) >= limit:
                    break
                rel_parents = [p.name for p in path.parents if p != root.parent]
                parsed = _parse_code(path.name, rel_parents)
                meta = manifest.get(path.name.lower())
                if meta and meta.get("code"):
                    parsed = (meta["code"], meta.get("archive_no") or meta["code"])
                if parsed is None:
                    report.skipped_unparsed += 1
                    continue
                code, archive_no = parsed
                archive_no = (meta or {}).get("archive_no") or archive_no
                site = (meta or {}).get("site_name") or site_name
                is_reference = "基准图" in path.name

                blob = path.read_bytes()
                sha = _sha256(blob)
                exists = session.scalar(
                    select(Asset.id).where(Asset.sha256 == sha, Asset.deleted_at.is_(None)).limit(1)
                )
                if exists:
                    report.skipped_duplicate += 1
                    continue

                ext = path.suffix.lower() or ".png"
                stored_name = f"{new_uuid().replace('-', '')}{ext}"
                dest = originals / stored_name
                if not dry_run:
                    dest.write_bytes(blob)
                    width = height = None
                    try:
                        from PIL import Image as _Image

                        with _Image.open(io.BytesIO(blob)) as im:
                            width, height = im.size
                    except Exception:  # noqa: BLE001, S110
                        pass
                    pattern = pattern_cache.get(code)
                    if pattern is None:
                        pattern = session.scalar(select(Pattern).where(Pattern.code == code))
                        if pattern is None:
                            kuan, color = code.split("-", 1)
                            pattern = Pattern(
                                id=new_uuid(),
                                code=code,
                                name=f"闽南花砖·款{kuan}色{color}",
                                description=f"热导入批次 {batch}",
                                status="active",
                            )
                            session.add(pattern)
                            session.flush()
                            report.new_patterns.append(code)
                        pattern_cache[code] = pattern
                    asset = Asset(
                        id=new_uuid(),
                        uploader_user_id=actor.id,
                        storage_key=f"assets/original/{stored_name}",
                        original_filename=path.name,
                        media_type=f"image/{ext.lstrip('.')}",
                        detected_format=ext.lstrip(".").upper(),
                        byte_size=len(blob),
                        width=width,
                        height=height,
                        sha256=sha,
                        kind="original",
                        status="active",
                        metadata_json={"import_batch": batch, "source_path": path.name},
                    )
                    session.add(asset)
                    session.flush()
                    sample = Sample(
                        id=new_uuid(),
                        asset_id=asset.id,
                        capture_batch_id=batch,
                        physical_tile_id=archive_no,
                        variant="reference" if is_reference else "normal",
                        split="train",
                        source="dataset-import",
                        data_origin="real",
                        relative_path=f"datasets/{batch}/{stored_name}",
                        sha256=sha,
                        label_status="confirmed",
                        training_eligible=True,
                        confirmed_by=actor.id,
                        governance_json={
                            "library_id": batch,
                            "archive_no": archive_no,
                            "kuan": code.split("-")[0],
                            "color": code.split("-")[-1],
                            "site_name": site,
                            "role": "base" if is_reference else "train",
                            "reference_image": is_reference,
                        },
                    )
                    session.add(sample)
                    session.flush()
                    session.add(
                        SamplePattern(
                            sample_id=sample.id,
                            pattern_id=pattern.id,
                            label_role="primary",
                            mapping_source="dataset-import",
                            confirmation_status="confirmed",
                            confirmed_by=actor.id,
                        )
                    )
                index_entries.append((code.split("-")[0], stored_name.rsplit(".", 1)[0], blob))
                report.imported += 1

            if dry_run:
                session.rollback()
            else:
                session.commit()

    if not dry_run and index_entries:
        from app.services import channel_b

        result = channel_b.add_templates(index_entries)
        report.index_added = int(result.get("added") or 0)
        report.index_reloaded = bool(result.get("reloaded"))
        if result.get("error"):
            report.errors.append(f"通道B索引追加失败：{result['error']}")
    return report
