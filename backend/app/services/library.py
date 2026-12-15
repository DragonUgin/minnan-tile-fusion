"""花砖库（登记表）业务：一图一行，档号 = 款-色-地-位-角，款|色 对应产品 ``patterns`` 一行。

规则直接沿用《花砖登记工具 v2》：
- 款 3 位、色 1 位、地 3 位、位 2 位、角 1 位；不知道就写 0。
- 填了款之后，色默认 1、位默认 00、角默认 0。
- 每个「款|色」可以指定一张基准图。
"""

import hashlib
import io
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.errors import AppError, bad_request, not_found
from app.core.security import utc_now
from app.models import Asset, Pattern, User
from app.models.library import LibraryItem
from app.services.audit import AuditService
from app.storage.local import LocalStorage

logger = logging.getLogger(__name__)

HEADER = (
    "档号", "款", "色", "地", "位", "角", "文件名", "相对路径", "地点名",
    "来源", "来源编号", "宽", "高", "长边", "等级", "权利", "备注",
)
# 登记工具里可改的字段（地随地点登记，这里一并允许改）
EDITABLE = ("kuan", "se", "di", "wei", "jiao", "place_name", "note", "source", "grade", "rights")
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp")
JIAO_TEXT = {"0": "未判", "1": "心", "2": "边", "3": "角"}


def _zfill(value: Any, width: int) -> str:
    text = str(value or "").strip()
    return text.zfill(width) if text.isdigit() else text


def normalize(item: LibraryItem) -> None:
    """与登记工具 apply_patch 相同的规整：款补零、缺省色/位/角。"""
    kuan = (item.kuan or "").strip()
    if kuan.isdigit():
        kuan = kuan.zfill(3)
    item.kuan = kuan
    if kuan:
        item.se = (item.se or "").strip() or "1"
        item.wei = _zfill(item.wei, 2) or "00"
        item.jiao = (item.jiao or "").strip() or "0"
        item.di = _zfill(item.di, 3) or "000"
    item.code = compose(kuan, item.se, item.di, item.wei, item.jiao)


def compose(kuan: str, se: str, di: str, wei: str, jiao: str) -> str:
    if not (kuan or "").strip():
        return ""
    return f"{_zfill(kuan, 3)}-{(se or '').strip() or '1'}-{_zfill(di, 3) or '000'}-{_zfill(wei, 2) or '00'}-{(jiao or '').strip() or '0'}"


def pattern_code(kuan: str, se: str) -> str:
    return f"{_zfill((kuan or '').strip(), 3)}-{(se or '').strip() or '1'}"


def ensure_pattern(session: Session, actor: User, kuan: str, se: str, audit: AuditService) -> Pattern | None:
    """款|色 在产品里必须有一行 ``patterns``（编码 ``003-1``），没有就建。"""
    if not (kuan or "").strip():
        return None
    code = pattern_code(kuan, se)
    pattern = session.scalar(select(Pattern).where(Pattern.code == code, Pattern.deleted_at.is_(None)))
    if pattern is None:
        pattern = Pattern(code=code, name=f"闽南花砖·款{_zfill(kuan, 3)}色{(se or '').strip() or '1'}", status="active")
        session.add(pattern)
        session.flush()
        audit.record(session, actor, "patterns.create", "pattern", pattern.id, details={"code": code, "via": "library"})
    return pattern


def item_dict(item: LibraryItem, *, with_urls: bool = True) -> dict[str, Any]:
    data = {
        "id": item.id,
        "code": item.code,
        "kuan": item.kuan,
        "se": item.se,
        "di": item.di,
        "wei": item.wei,
        "jiao": item.jiao,
        "jiao_text": JIAO_TEXT.get(item.jiao or "0", item.jiao or "未判"),
        "pattern_id": item.pattern_id,
        "pattern_code": pattern_code(item.kuan, item.se) if item.kuan else "",
        "filename": item.filename,
        "place_name": item.place_name,
        "source": item.source,
        "source_no": item.source_no,
        "width": item.width,
        "height": item.height,
        "long_side": item.long_side,
        "grade": item.grade,
        "rights": item.rights,
        "note": item.note,
        "is_base": bool(item.is_base),
        "origin": item.origin,
        "asset_id": item.asset_id,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    }
    if with_urls:
        data["image_url"] = f"/api/v1/library/items/{item.id}/image"
        data["thumb_url"] = f"/api/v1/library/items/{item.id}/thumb"
    return data


def library_root(storage: LocalStorage) -> Path:
    root = storage.root / "library"
    root.mkdir(parents=True, exist_ok=True)
    return root


def image_path(storage: LocalStorage, session: Session, item: LibraryItem) -> Path | None:
    """导入的图在 storage/library 下；登记新增的图在受控资产里。"""
    if item.asset_id:
        asset = session.get(Asset, item.asset_id)
        if asset is None:
            return None
        try:
            return storage.path_for(asset.storage_key)
        except AppError:
            return None
    if not item.rel_path:
        return None
    root = library_root(storage).resolve()
    path = (root / item.rel_path).resolve()
    if root not in path.parents:
        return None
    return path if path.is_file() else None


def read_image(storage: LocalStorage, session: Session, item: LibraryItem) -> tuple[bytes, str]:
    path = image_path(storage, session, item)
    if path is None:
        raise not_found("花砖库图片")
    suffix = path.suffix.lower()
    mime = {".png": "image/png", ".webp": "image/webp"}.get(suffix, "image/jpeg")
    return path.read_bytes(), mime


def make_thumb(data: bytes, size: int) -> bytes:
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("RGB")
        im.thumbnail((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=84, optimize=True)
        return buf.getvalue()


def read_thumb(storage: LocalStorage, session: Session, item: LibraryItem, size: int) -> bytes:
    path = image_path(storage, session, item)
    if path is None:
        raise not_found("花砖库图片")
    stat = path.stat()
    key = hashlib.sha1(f"{path}|{stat.st_mtime_ns}|{stat.st_size}|{size}".encode("utf-8")).hexdigest()
    cache_dir = library_root(storage) / ".thumbs"
    cache = cache_dir / f"{key}.jpg"
    if cache.is_file():
        return cache.read_bytes()
    try:
        thumb = make_thumb(path.read_bytes(), size)
    except (UnidentifiedImageError, OSError) as exc:
        raise not_found("花砖库图片") from exc
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(thumb)
    return thumb


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def import_package(
    session: Session,
    actor: User,
    storage: LocalStorage,
    audit: AuditService,
    package_dir: Path,
) -> dict[str, Any]:
    """导入「花砖库_日期」登记表包：档号登记表.csv + images/ + _基准图.json。

    同一相对路径只导入一次，重复执行不会重复建行，也不覆盖后台已修改的行。
    """
    import csv

    package_dir = Path(package_dir).resolve()
    csv_path = package_dir if package_dir.is_file() else package_dir / "档号登记表.csv"
    if not csv_path.is_file():
        raise not_found("档号登记表.csv")
    package_dir = csv_path.parent
    base_map: dict[str, str] = {}
    base_file = package_dir / "_基准图.json"
    if base_file.is_file():
        try:
            base_map = json.loads(base_file.read_text(encoding="utf-8"))
        except ValueError:
            base_map = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    existing = set(session.scalars(select(LibraryItem.rel_path).where(LibraryItem.rel_path != "")))
    folder = package_dir.name
    added = skipped = 0
    colorways: set[str] = set()
    for row in rows:
        rel = (row.get("相对路径") or "").strip()
        if not rel or rel in existing:
            skipped += 1
            continue
        source_path = package_dir / rel
        target_rel = f"{folder}/{Path(rel).as_posix()}"
        if target_rel in existing:
            skipped += 1
            continue
        if source_path.is_file() and source_path.suffix.lower() in IMG_EXT:
            _link_or_copy(source_path, library_root(storage) / target_rel)
            stored_rel = target_rel
        else:
            stored_rel = ""
        item = LibraryItem(
            kuan=(row.get("款") or "").strip(),
            se=(row.get("色") or "").strip(),
            di=(row.get("地") or "").strip(),
            wei=(row.get("位") or "").strip(),
            jiao=(row.get("角") or "").strip(),
            filename=(row.get("文件名") or Path(rel).name).strip(),
            rel_path=stored_rel,
            place_name=(row.get("地点名") or "").strip(),
            source=(row.get("来源") or "").strip(),
            source_no=(row.get("来源编号") or "").strip(),
            width=(row.get("宽") or "").strip(),
            height=(row.get("高") or "").strip(),
            long_side=(row.get("长边") or "").strip(),
            grade=(row.get("等级") or "").strip(),
            rights=(row.get("权利") or "").strip(),
            note=(row.get("备注") or "").strip(),
            origin="import",
        )
        normalize(item)
        if item.kuan:
            item.pattern_id = ensure_pattern(session, actor, item.kuan, item.se, audit).id
            colorways.add(pattern_code(item.kuan, item.se))
            if base_map.get(f"{item.kuan}|{item.se}") == rel:
                item.is_base = True
        session.add(item)
        existing.add(stored_rel)
        added += 1
    session.flush()
    # 导入后补齐基准：没有基准的「款|色」用第一张图顶上
    _fill_missing_bases(session)
    audit.record(
        session, actor, "library.import", "library", None,
        details={"package": str(package_dir), "added": added, "skipped": skipped},
    )
    return {"added": added, "skipped": skipped, "package": str(package_dir), "total": len(existing)}


def _fill_missing_bases(session: Session) -> int:
    filled = 0
    keys = session.execute(
        select(LibraryItem.kuan, LibraryItem.se).where(LibraryItem.kuan != "").distinct()
    ).all()
    for kuan, se in keys:
        has = session.scalar(
            select(func.count()).select_from(LibraryItem).where(
                LibraryItem.kuan == kuan, LibraryItem.se == se, LibraryItem.is_base.is_(True)
            )
        )
        if has:
            continue
        first = session.scalar(
            select(LibraryItem).where(LibraryItem.kuan == kuan, LibraryItem.se == se)
            .order_by(LibraryItem.rel_path != "", LibraryItem.rel_path)
        )
        if first is not None:
            first.is_base = True
            filled += 1
    return filled


def set_base(session: Session, item: LibraryItem, clear: bool) -> None:
    if not item.kuan:
        raise bad_request("VALIDATION_ERROR", "先填款/色，才能设基准图")
    if clear:
        item.is_base = False
        return
    for other in session.scalars(
        select(LibraryItem).where(LibraryItem.kuan == item.kuan, LibraryItem.se == item.se, LibraryItem.id != item.id)
    ):
        other.is_base = False
    item.is_base = True


def search_filter(statement, q: str):
    if not q:
        return statement
    escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    like = f"%{escaped}%"
    return statement.where(
        or_(
            LibraryItem.code.ilike(like, escape="\\"),
            LibraryItem.kuan.ilike(like, escape="\\"),
            LibraryItem.se.ilike(like, escape="\\"),
            LibraryItem.di.ilike(like, escape="\\"),
            LibraryItem.place_name.ilike(like, escape="\\"),
            LibraryItem.filename.ilike(like, escape="\\"),
            LibraryItem.note.ilike(like, escape="\\"),
        )
    )


def item_count(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(LibraryItem)) or 0


def newest_items(session: Session, limit: int) -> list[LibraryItem]:
    return list(session.scalars(select(LibraryItem).order_by(LibraryItem.created_at.desc()).limit(limit)))


def touch(item: LibraryItem) -> None:
    item.updated_at = utc_now()


def auto_import_if_empty(settings: Any) -> dict[str, Any] | None:
    """花砖库为空且配置了登记表包（APP_LIBRARY_PACKAGE）时，启动自动导入一次。"""
    package = getattr(settings, "library_package", "") or ""
    if not package or not Path(package).is_dir():
        return None
    from app.db.session import session_scope
    from app.models import User

    with session_scope() as session:
        if item_count(session):
            return None
        actor = session.scalar(select(User).where(User.role == "admin").order_by(User.created_at))
        if actor is None:
            logger.warning("花砖库为空但没有管理员账号，跳过自动导入")
            return None
        result = import_package(session, actor, LocalStorage(settings), AuditService(), Path(package))
        logger.info("花砖库自动导入：%s", result)
        return result
