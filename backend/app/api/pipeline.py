from typing import Literal

from fastapi import APIRouter, Response
from fastapi.responses import Response as PlainResponse
from sqlalchemy import select

from app.api.deps import Admin, Database, get_asset_service, get_audit_service, get_storage
from app.core.responses import success
from app.core.errors import not_found
from app.core.security import isoformat
from app.models import AnnotationTask, PRPoolItem, RegistrationTask
from app.services import pipeline

router = APIRouter(prefix="/pipeline", tags=["pipeline"])


@router.get("/overview")
def overview(actor: Admin, session: Database) -> Response:
    def count(model, *criteria) -> int:
        statement = select(model)
        for criterion in criteria:
            statement = statement.where(criterion)
        return len(session.scalars(statement).all())

    return success(
        {
            "pr": {
                "pending": count(PRPoolItem, PRPoolItem.status == "pending"),
                "accepted": count(PRPoolItem, PRPoolItem.status == "accepted"),
                "processed": count(PRPoolItem, PRPoolItem.status == "processed"),
                "rejected": count(PRPoolItem, PRPoolItem.status == "rejected"),
            },
            "annotation": {
                "open": count(AnnotationTask, AnnotationTask.status != "completed"),
                "completed": count(AnnotationTask, AnnotationTask.status == "completed"),
            },
            "registration": {
                "pending": count(RegistrationTask, RegistrationTask.status == "pending"),
                "registered": count(RegistrationTask, RegistrationTask.status == "registered"),
                "skipped": count(RegistrationTask, RegistrationTask.status == "skipped"),
            },
        }
    )


@router.get("/registration-meta")
def registration_meta(actor: Admin, session: Database) -> Response:
    """登记页需要的选项：全部款及其配色、地代码与地点名、下一个新款号。"""
    from sqlalchemy import func

    from app.models import LibraryItem

    rows = session.execute(
        select(LibraryItem.kuan, LibraryItem.se, LibraryItem.di, LibraryItem.place_name, func.count(LibraryItem.id))
        .where(LibraryItem.kuan != "")
        .group_by(LibraryItem.kuan, LibraryItem.se, LibraryItem.di, LibraryItem.place_name)
    ).all()
    kuan: dict[str, dict] = {}
    places: dict[str, dict] = {}
    for k, se, di, place, count in rows:
        entry = kuan.setdefault(k, {"kuan": k, "title": f"款{k}", "colorways": {}})
        color = entry["colorways"].setdefault(str(se or "1"), {"se": str(se or "1"), "count": 0})
        color["count"] += int(count)
        if di:
            slot = places.setdefault(di, {"di": di, "names": {}, "count": 0})
            slot["count"] += int(count)
            if place:
                slot["names"][place] = slot["names"].get(place, 0) + int(count)
    numbers = [int(value) for value in kuan if value.isdigit()]
    covers = dict(
        session.execute(
            select(LibraryItem.kuan, func.min(LibraryItem.id)).where(LibraryItem.kuan != "").group_by(LibraryItem.kuan)
        ).all()
    )
    for key, entry in kuan.items():
        entry["colorways"] = sorted(entry["colorways"].values(), key=lambda c: int(c["se"]) if c["se"].isdigit() else 99)
        entry["count"] = sum(c["count"] for c in entry["colorways"])
        entry["cover_thumb_url"] = f"/api/v1/library/items/{covers[key]}/thumb?s=160" if key in covers else None
    place_list = sorted(places.values(), key=lambda p: -p["count"])
    for slot in place_list:
        slot["name"] = max(slot["names"].items(), key=lambda kv: kv[1])[0] if slot["names"] else ""
    return success(
        {
            "kuan": sorted(kuan.values(), key=lambda e: e["kuan"]),
            "places": place_list,
            "next_kuan": f"{(max(numbers) + 1) if numbers else 1:03d}",
        }
    )


@router.post("/pr-pool/{item_id}/annotate")
def enter_annotation(item_id: str, actor: Admin, session: Database) -> Response:
    """① 通过并进入标注：创建/复用 annotation_task，登记原图，返回工作台地址（新页面打开）。"""
    annotation = pipeline.open_annotation(session, actor.user, get_storage(), item_id)
    item = session.get(PRPoolItem, annotation.pr_item_id)
    return success(
        {
            **pipeline.annotation_dict(annotation),
            "pr_status": item.status if item else None,
        }
    )


@router.get("/annotation-tasks")
def list_annotation_tasks(actor: Admin, session: Database) -> Response:
    rows = session.scalars(select(AnnotationTask).order_by(AnnotationTask.created_at.desc())).all()
    return success({"items": [pipeline.annotation_dict(row) for row in rows]})


@router.get("/registration-tasks")
def list_registration_tasks(
    actor: Admin,
    session: Database,
    status: Literal["pending", "registered", "skipped"] | None = "pending",
) -> Response:
    statement = select(RegistrationTask)
    if status:
        statement = statement.where(RegistrationTask.status == status)
    rows = session.scalars(statement.order_by(RegistrationTask.created_at)).all()
    return success({"items": [pipeline.registration_dict(row) for row in rows]})


@router.get("/registration-tasks/{registration_id}/image")
def registration_image(registration_id: str, actor: Admin, session: Database) -> Response:
    row = session.get(RegistrationTask, registration_id)
    if row is None:
        raise not_found("登记任务")
    data, ctype = pipeline.read_registration_image(row)
    return PlainResponse(data, media_type=ctype, headers={"Cache-Control": "no-store"})


@router.post("/registration-tasks/{registration_id}/register")
def register_item(registration_id: str, payload: dict, actor: Admin, session: Database) -> Response:
    """③④ 登记：拼五段档号，写入 lib_items + patterns，PR 视情况标记 processed。"""
    row = pipeline.register(
        session, actor.user, get_storage(), get_asset_service(), get_audit_service(), registration_id, payload
    )
    return success(pipeline.registration_dict(row))


@router.post("/registration-tasks/{registration_id}/skip")
def skip_item(registration_id: str, payload: dict | None, actor: Admin, session: Database) -> Response:
    row = pipeline.skip(session, actor.user, get_audit_service(), registration_id, str((payload or {}).get("note") or ""))
    return success(pipeline.registration_dict(row))


@router.get("/pr-pool/{item_id}/timeline")
def timeline(item_id: str, actor: Admin, session: Database) -> Response:
    """复核台右侧：这条 PR 在生产线上的进度。"""
    item = session.get(PRPoolItem, item_id)
    if item is None:
        raise not_found("PR 条目")
    annotations = session.scalars(select(AnnotationTask).where(AnnotationTask.pr_item_id == item_id)).all()
    registrations = session.scalars(select(RegistrationTask).where(RegistrationTask.pr_item_id == item_id)).all()
    return success(
        {
            "pr": {"id": item.id, "status": item.status, "reviewed_at": isoformat(item.reviewed_at)},
            "annotations": [pipeline.annotation_dict(row) for row in annotations],
            "registrations": [pipeline.registration_dict(row) for row in registrations],
        }
    )
