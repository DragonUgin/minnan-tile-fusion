"""花砖库接口：登记表（一图一行）+ 款 → 款|色 → 图 分组；管理端增删改查、基准、导入、导出。"""

import base64
import csv
import io
import logging
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import Response as RawResponse
from sqlalchemy import func, select

from app.api.deps import (
    Admin,
    Authenticated,
    Database,
    SettingsDependency,
    get_asset_service,
    get_audit_service,
    get_storage,
)
from app.core.config import Settings
from app.core.errors import AppError, bad_request, not_found
from app.core.responses import success
from app.models import Pattern
from app.models.library import LibraryItem
from app.services import library as lib
from app.services.assets import AssetService
from app.services.audit import AuditService
from app.storage.local import LocalStorage

router = APIRouter(prefix="/library", tags=["library"])
logger = logging.getLogger(__name__)


def _get(session: Database, item_id: str) -> LibraryItem:
    item = session.get(LibraryItem, item_id)
    if item is None:
        raise not_found("花砖库条目")
    return item


def _pattern_map(session: Database) -> dict[str, Pattern]:
    return {
        pattern.code: pattern
        for pattern in session.scalars(select(Pattern).where(Pattern.deleted_at.is_(None)))
    }


def _colorway_groups(session: Database, kuan: str | None = None) -> list[dict[str, Any]]:
    """按 款|色 聚合：张数、基准图（无基准时取第一张做代表图）。"""
    statement = (
        select(LibraryItem.kuan, LibraryItem.se, func.count(LibraryItem.id))
        .where(LibraryItem.kuan != "")
        .group_by(LibraryItem.kuan, LibraryItem.se)
        .order_by(LibraryItem.kuan, LibraryItem.se)
    )
    if kuan is not None:
        statement = statement.where(LibraryItem.kuan == kuan)
    patterns = _pattern_map(session)
    groups = []
    for row_kuan, se, count in session.execute(statement):
        base = session.scalar(
            select(LibraryItem)
            .where(LibraryItem.kuan == row_kuan, LibraryItem.se == se, LibraryItem.is_base.is_(True))
            .limit(1)
        )
        representative = base or session.scalar(
            select(LibraryItem)
            .where(LibraryItem.kuan == row_kuan, LibraryItem.se == se)
            .order_by(LibraryItem.is_base.desc(), LibraryItem.created_at)
            .limit(1)
        )
        code = lib.pattern_code(row_kuan, se)
        pattern = patterns.get(code)
        groups.append(
            {
                "kuan": row_kuan,
                "se": se,
                "code": code,
                "title": f"款{row_kuan}色{se}",
                "count": count,
                "has_base": base is not None,
                "base_id": base.id if base else None,
                "thumb_url": f"/api/v1/library/items/{representative.id}/thumb" if representative else None,
                "pattern_id": pattern.id if pattern else None,
            }
        )
    return groups


@router.get("/overview")
def overview(principal: Authenticated, session: Database) -> Response:
    total = session.scalar(select(func.count()).select_from(LibraryItem)) or 0
    pending = session.scalar(select(func.count()).select_from(LibraryItem).where(LibraryItem.kuan == "")) or 0
    kuan_count = session.scalar(
        select(func.count(func.distinct(LibraryItem.kuan))).where(LibraryItem.kuan != "")
    ) or 0
    colorway_count = len(_colorway_groups(session))
    bases = session.scalar(
        select(func.count()).select_from(LibraryItem).where(LibraryItem.is_base.is_(True))
    ) or 0
    without_base = sum(1 for group in _colorway_groups(session) if not group["has_base"])
    places = session.scalar(
        select(func.count(func.distinct(LibraryItem.di))).where(LibraryItem.kuan != "", LibraryItem.di != "")
    ) or 0
    numbers = [int(value) for value in session.scalars(select(LibraryItem.kuan).where(LibraryItem.kuan != "").distinct()) if value.isdigit()]
    return success(
        {
            "items_total": total,
            "items_pending": pending,
            "kuan_total": kuan_count,
            "colorway_total": colorway_count,
            "base_total": bases,
            "colorway_without_base": without_base,
            "place_total": places,
            "next_kuan": f"{(max(numbers) + 1) if numbers else 1:03d}",
        }
    )


@router.get("/kuan")
def list_kuan(
    principal: Authenticated,
    session: Database,
    q: str | None = Query(None, max_length=64),
) -> Response:
    groups = _colorway_groups(session)
    counts = dict(
        session.execute(
            select(LibraryItem.kuan, func.count(LibraryItem.id))
            .where(LibraryItem.kuan != "")
            .group_by(LibraryItem.kuan)
        ).all()
    )
    by_kuan: dict[str, list[dict[str, Any]]] = {}
    for group in groups:
        by_kuan.setdefault(group["kuan"], []).append(group)
    needle = (q or "").strip().lower()
    items = []
    for kuan in sorted(by_kuan):
        colorways = by_kuan[kuan]
        if needle and needle not in kuan.lower() and needle not in f"款{kuan}".lower():
            continue
        cover = next((group for group in colorways if group["thumb_url"]), None)
        items.append(
            {
                "kuan": kuan,
                "title": f"款{kuan}",
                "colorway_count": len(colorways),
                "item_count": counts.get(kuan, 0),
                "cover_thumb_url": cover["thumb_url"] if cover else None,
                "colorways": colorways,
            }
        )
    return success({"items": items, "kuan_total": len(items)})


@router.get("/kuan/{kuan}")
def get_kuan(principal: Authenticated, session: Database, kuan: str) -> Response:
    kuan = lib._zfill(kuan, 3)
    groups = _colorway_groups(session, kuan)
    if not groups:
        raise not_found("款")
    for group in groups:
        group["items"] = [
            lib.item_dict(item)
            for item in session.scalars(
                select(LibraryItem)
                .where(LibraryItem.kuan == kuan, LibraryItem.se == group["se"])
                .order_by(LibraryItem.is_base.desc(), LibraryItem.created_at)
            )
        ]
    places = [
        row[0]
        for row in session.execute(
            select(LibraryItem.place_name)
            .where(LibraryItem.kuan == kuan, LibraryItem.place_name != "")
            .distinct()
            .order_by(LibraryItem.place_name)
        )
    ]
    return success(
        {
            "kuan": kuan,
            "title": f"款{kuan}",
            "colorway_count": len(groups),
            "item_count": sum(group["count"] for group in groups),
            "places": places,
            "colorways": groups,
        }
    )


@router.get("/items")
def list_items(
    principal: Authenticated,
    session: Database,
    q: str | None = Query(None, max_length=64),
    kuan: str | None = Query(None, max_length=8),
    se: str | None = Query(None, max_length=4),
    base: bool | None = None,
    pending: bool | None = None,
    limit: int = Query(2000, ge=1, le=5000),
) -> Response:
    statement = select(LibraryItem).order_by(LibraryItem.kuan, LibraryItem.se, LibraryItem.created_at)
    if kuan is not None:
        statement = statement.where(LibraryItem.kuan == (lib._zfill(kuan, 3) if kuan else ""))
    if se:
        statement = statement.where(LibraryItem.se == se)
    if base:
        statement = statement.where(LibraryItem.is_base.is_(True))
    if pending:
        statement = statement.where(LibraryItem.kuan == "")
    statement = lib.search_filter(statement, q)
    items = [lib.item_dict(item) for item in session.scalars(statement.limit(limit))]
    return success({"items": items, "total": len(items)})


@router.get("/items/{item_id}/thumb")
def item_thumb(
    item_id: str,
    principal: Authenticated,
    session: Database,
    storage: Annotated[LocalStorage, Depends(get_storage)],
    s: int = Query(256, ge=32, le=1024),
) -> RawResponse:
    item = _get(session, item_id)
    return RawResponse(
        lib.read_thumb(storage, session, item, s),
        media_type="image/jpeg",
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.get("/items/{item_id}/image")
def item_image(
    item_id: str,
    principal: Authenticated,
    session: Database,
    storage: Annotated[LocalStorage, Depends(get_storage)],
) -> RawResponse:
    item = _get(session, item_id)
    data, mime = lib.read_image(storage, session, item)
    return RawResponse(data, media_type=mime, headers={"Cache-Control": "private, max-age=3600"})


@router.patch("/items/{item_id}")
def patch_item(
    item_id: str,
    payload: dict[str, Any],
    admin: Admin,
    session: Database,
    audit: Annotated[AuditService, Depends(get_audit_service)],
) -> Response:
    """修改登记字段（款/色/地/位/角/地点名/备注等），档号自动重拼。"""
    item = _get(session, item_id)
    changes = {key: str(value).strip() for key, value in payload.items() if key in lib.EDITABLE}
    if not changes:
        raise bad_request("VALIDATION_ERROR", "没有可修改的字段")
    try:
        for key, value in changes.items():
            setattr(item, key, value)
        lib.normalize(item)
        lib.touch(item)
        if item.kuan:
            item.pattern_id = lib.ensure_pattern(session, admin.user, item.kuan, item.se, audit).id
            if item.is_base:
                lib.set_base(session, item, clear=False)
        else:
            item.pattern_id = None
            item.is_base = False
        lib._fill_missing_bases(session)
        audit.record(session, admin.user, "library.patch", "library_item", item.id, details=changes)
        session.commit()
        return success(lib.item_dict(item))


    except Exception:
        session.rollback()
        raise
@router.post("/items/{item_id}/base")
def set_base(
    item_id: str,
    payload: dict[str, Any],
    admin: Admin,
    session: Database,
    audit: Annotated[AuditService, Depends(get_audit_service)],
) -> Response:
    item = _get(session, item_id)
    clear = bool(payload.get("clear"))
    try:
        lib.set_base(session, item, clear=clear)
        lib.touch(item)
        audit.record(session, admin.user, "library.base", "library_item", item.id, details={"clear": clear})
        session.commit()
        return success(lib.item_dict(item))


    except Exception:
        session.rollback()
        raise
@router.delete("/items/{item_id}")
def delete_item(
    item_id: str,
    admin: Admin,
    session: Database,
    audit: Annotated[AuditService, Depends(get_audit_service)],
) -> Response:
    item = _get(session, item_id)
    try:
        summary = {"kuan": item.kuan, "se": item.se, "filename": item.filename}
        was_base = item.is_base
        session.delete(item)
        session.flush()
        if was_base:
            lib._fill_missing_bases(session)
        audit.record(session, admin.user, "library.delete", "library_item", item_id, details=summary)
        session.commit()
    except Exception:
        session.rollback()
        raise
    return success({"deleted": item_id})


@router.post("/items")
def create_item(
    payload: dict[str, Any],
    admin: Admin,
    session: Database,
    audit: Annotated[AuditService, Depends(get_audit_service)],
    storage: Annotated[LocalStorage, Depends(get_storage)],
    assets: Annotated[AssetService, Depends(get_asset_service)],
) -> Response:
    """登记一张新图：图片来自已入库资产（asset_id）、base64 图片或登记表包里的相对路径。"""
    try:
        asset_id = str(payload.get("asset_id") or "").strip() or None
        image_b64 = str(payload.get("image_base64") or "").strip()
        dims: dict[str, str] = {}
        if image_b64:
            if "," in image_b64[:64]:
                image_b64 = image_b64.split(",", 1)[1]
            stored = storage.store_image(io.BytesIO(base64.b64decode(image_b64)), str(payload.get("filename") or "register.png"), kind="derived")
            asset = assets.create_image(session, admin.user, stored, kind="derived")
            asset_id = asset.id
            dims = {"width": str(stored.width or ""), "height": str(stored.height or ""), "long_side": str(max(stored.width or 0, stored.height or 0) or "")}
        item = LibraryItem(
            asset_id=asset_id,
            rel_path=str(payload.get("rel_path") or "").strip(),
            filename=str(payload.get("filename") or "").strip(),
            place_name=str(payload.get("place_name") or "").strip(),
            source=str(payload.get("source") or "标注登记").strip(),
            source_no=str(payload.get("source_no") or "").strip(),
            grade=str(payload.get("grade") or "").strip(),
            rights=str(payload.get("rights") or "").strip(),
            note=str(payload.get("note") or "").strip(),
            kuan=str(payload.get("kuan") or "").strip(),
            se=str(payload.get("se") or "").strip(),
            di=str(payload.get("di") or "").strip(),
            wei=str(payload.get("wei") or "").strip(),
            jiao=str(payload.get("jiao") or "").strip(),
            origin="register",
        )
        if not asset_id and not item.rel_path:
            raise bad_request("VALIDATION_ERROR", "缺少图片：请提供 asset_id、image_base64 或 rel_path")
        session.add(item)
        session.flush()
        lib.normalize(item)
        if item.kuan:
            item.pattern_id = lib.ensure_pattern(session, admin.user, item.kuan, item.se, audit).id
        for key, value in dims.items():
            setattr(item, key, value)
        session.flush()
        lib._fill_missing_bases(session)
        audit.record(
            session, admin.user, "library.create", "library_item", item.id,
            details={"code": item.code, "kuan": item.kuan, "se": item.se},
        )
        session.commit()
        return success(lib.item_dict(item), 201)


    except Exception:
        session.rollback()
        raise
@router.get("/import-candidates")
def import_candidates(admin: Admin, settings: SettingsDependency) -> Response:
    """白名单目录里的登记表包（含 档号登记表.csv 的目录）。"""
    found: list[dict[str, str]] = []
    roots = list(settings.import_allowlist.values())
    if settings.library_package:
        roots.append(settings.library_package)
    seen: set[str] = set()
    for value in roots:
        root = Path(value)
        for candidate in [root, *sorted(root.glob("*"))] if root.is_dir() else []:
            if candidate.is_dir() and (candidate / "档号登记表.csv").is_file():
                key = str(candidate.resolve())
                if key not in seen:
                    seen.add(key)
                    found.append({"path": str(candidate), "name": candidate.name})
    return success({"items": found})


def _allowed_package(settings: Settings, raw_path: str) -> Path:
    path = Path(raw_path).resolve()
    roots = [Path(value).resolve() for value in settings.import_allowlist.values()]
    if settings.library_package:
        roots.append(Path(settings.library_package).resolve())
    if path.is_file():
        path = path.parent
    if not roots or not any(root == path or root in path.parents for root in roots):
        raise AppError(403, "FORBIDDEN", "该路径不在导入白名单内，请先在配置里放行登记表包所在目录")
    if not (path / "档号登记表.csv").is_file():
        raise not_found("档号登记表.csv")
    return path


@router.post("/import-package")
def import_package(
    payload: dict[str, Any],
    admin: Admin,
    session: Database,
    settings: SettingsDependency,
    audit: Annotated[AuditService, Depends(get_audit_service)],
    storage: Annotated[LocalStorage, Depends(get_storage)],
) -> Response:
    """导入「花砖库_日期」登记表包：档号登记表.csv + images/ + _基准图.json。重复导入不会重复建行。"""
    package = _allowed_package(settings, str(payload.get("path") or ""))
    try:
        with session.begin():
            result = lib.import_package(session, admin.user, storage, audit, package)
    except AppError:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.exception("登记表包导入失败")
        raise bad_request("IMPORT_FAILED", f"导入失败：{exc}") from exc
    return success(result)


@router.get("/export.csv")
def export_csv(admin: Admin, session: Database) -> RawResponse:
    """按登记工具表头导出整张登记表，可直接拷回登记工具使用。"""
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(lib.HEADER), extrasaction="ignore")
    writer.writeheader()
    for item in session.scalars(select(LibraryItem).order_by(LibraryItem.kuan, LibraryItem.se, LibraryItem.created_at)):
        writer.writerow(
            {
                "档号": item.code,
                "款": item.kuan,
                "色": item.se,
                "地": item.di,
                "位": item.wei,
                "角": item.jiao,
                "文件名": item.filename,
                "相对路径": item.rel_path,
                "地点名": item.place_name,
                "来源": item.source,
                "来源编号": item.source_no,
                "宽": item.width,
                "高": item.height,
                "长边": item.long_side,
                "等级": item.grade,
                "权利": item.rights,
                "备注": item.note,
            }
        )
    return RawResponse(
        b"\xef\xbb\xbf" + buffer.getvalue().encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="library.csv"'},
    )
