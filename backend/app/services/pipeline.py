"""资产生产线（PR 池 → 标注 → 登记 → 花砖库 → PR processed）的业务逻辑。"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import AppError, bad_request, conflict, not_found
from app.core.security import utc_now
from app.models import AnnotationTask, Asset, LibraryItem, PRPoolItem, RecognitionTask, RegistrationTask, User
from app.services import annotation as workbench
from app.services import library as lib


def pr_status_text(status: str) -> str:
    return {"pending": "待复核", "accepted": "已通过", "rejected": "未通过", "processed": "已入库"}.get(status, status)


# ---------------------------------------------------------------------------
# ① 进入标注
# ---------------------------------------------------------------------------


def open_annotation(session: Session, actor: User, storage: Any, pr_item_id: str) -> AnnotationTask:
    item = session.get(PRPoolItem, pr_item_id)
    if item is None:
        raise not_found("PR 条目")
    if item.status == "rejected":
        raise bad_request("PR_STATE_CONFLICT", "未通过的条目不能进入标注")
    if item.status == "pending":
        item.status = "accepted"
        item.reviewed_by = actor.id
        item.reviewed_at = utc_now()
    task = session.get(RecognitionTask, item.task_id)
    if task is None:
        raise not_found("识别任务")
    asset = session.get(Asset, task.original_asset_id)
    if asset is None:
        raise not_found("原图")
    annotation = session.scalar(select(AnnotationTask).where(AnnotationTask.pr_item_id == item.id))
    if annotation is None:
        annotation = AnnotationTask(pr_item_id=item.id, task_id=task.id, image_id="", created_by=actor.id)
        session.add(annotation)
        session.flush()
        annotation.image_id = workbench.image_id_for(annotation.id)
    if annotation.status == "pending":
        annotation.status = "annotating"
    source = Path(storage.path_for(asset.storage_key))
    if not source.is_file():
        raise not_found("原图文件")
    workbench.register_image(annotation.image_id, source, asset.original_filename or f"{task.id}.png")
    session.commit()
    return annotation


def annotation_url(annotation: AnnotationTask) -> str:
    return f"/annotate?image_id={annotation.image_id}"


# ---------------------------------------------------------------------------
# ② 导出完成 → 登记任务
# ---------------------------------------------------------------------------


def on_exported(session: Session, image_id: str) -> dict[str, Any] | None:
    """工作台正式导出后调用：标注任务 completed，并为每块导出砖建一个登记任务（幂等）。"""
    annotation = session.scalar(select(AnnotationTask).where(AnnotationTask.image_id == image_id))
    if annotation is None:
        return None  # 不是生产线里的图（工作台自己上传的），不管
    data = workbench.read_annotation(image_id)
    if not data:
        return None
    bricks = data.get("bricks") or []
    existing = {
        row.brick_id
        for row in session.scalars(select(RegistrationTask).where(RegistrationTask.annotation_task_id == annotation.id))
    }
    created = 0
    for brick in bricks:
        brick_id = str(brick.get("brick_id") or "")
        if not brick_id or brick_id in existing:
            continue
        session.add(
            RegistrationTask(
                annotation_task_id=annotation.id,
                pr_item_id=annotation.pr_item_id,
                image_id=image_id,
                brick_id=brick_id,
                final_image=str(brick.get("final_image") or ""),
                worth_cleaning=bool(brick.get("worth_cleaning", True)),
                pattern_type=str(brick.get("pattern_type") or ""),
                final_shape=str(brick.get("final_shape") or ""),
                width=int(brick.get("final_width") or 0),
                height=int(brick.get("final_height") or 0),
            )
        )
        created += 1
    annotation.brick_count = len(bricks)
    annotation.status = "completed"
    annotation.exported_at = utc_now()
    session.commit()
    return {"annotation_task_id": annotation.id, "bricks": len(bricks), "created": created}


# ---------------------------------------------------------------------------
# ③④ 登记 → 写入花砖库
# ---------------------------------------------------------------------------

JIAO_OPTIONS = ("0", "1", "2", "3")
WEI_MAX = 99


def register(
    session: Session,
    actor: User,
    storage: Any,
    assets: Any,
    audit: Any,
    registration_id: str,
    payload: dict[str, Any],
) -> RegistrationTask:
    registration = session.get(RegistrationTask, registration_id)
    if registration is None:
        raise not_found("登记任务")
    if registration.status == "registered":
        raise conflict("REGISTRATION_DONE", "这块砖已经登记过了")
    kuan = str(payload.get("kuan") or "").strip()
    se = str(payload.get("se") or "1").strip() or "1"
    di = str(payload.get("di") or "900").strip() or "900"
    wei = str(payload.get("wei") or "00").strip() or "00"
    jiao = str(payload.get("jiao") or "0").strip() or "0"
    if not (kuan.isdigit() and 1 <= len(kuan) <= 3):
        raise bad_request("VALIDATION_ERROR", "款号应为 1–3 位数字")
    if not (se.isdigit() and len(se) == 1):
        raise bad_request("VALIDATION_ERROR", "色号应为 1 位数字")
    if not (di.isdigit() and len(di) == 3):
        raise bad_request("VALIDATION_ERROR", "地应为 3 位数字")
    if not (wei.isdigit() and len(wei) == 2):
        raise bad_request("VALIDATION_ERROR", "位应为 2 位数字")
    if jiao not in JIAO_OPTIONS:
        raise bad_request("VALIDATION_ERROR", "角只能是 0/1/2/3")

    source = workbench.dataset_root() / registration.final_image
    if not source.is_file():
        raise not_found("成品图")
    with Image.open(source) as handle:
        image = handle.convert("RGBA") if handle.mode in ("RGBA", "LA", "P") else handle.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, "PNG")
    stored = storage.store_image(io.BytesIO(buffer.getvalue()), f"{registration.brick_id}.png", kind="derived")
    asset = assets.create_image(session, actor, stored, kind="derived")

    item = LibraryItem(
        asset_id=asset.id,
        rel_path="",
        filename=f"{registration.brick_id}.png",
        place_name=str(payload.get("place_name") or "").strip(),
        source=str(payload.get("source") or "用户反馈登记").strip(),
        source_no=str(payload.get("source_no") or registration.pr_item_id).strip(),
        grade=str(payload.get("grade") or "").strip(),
        rights=str(payload.get("rights") or "").strip(),
        note=str(payload.get("note") or "").strip(),
        kuan=kuan,
        se=se,
        di=di,
        wei=wei,
        jiao=jiao,
        origin="register",
        width=str(stored.width or ""),
        height=str(stored.height or ""),
        long_side=str(max(stored.width or 0, stored.height or 0) or ""),
    )
    session.add(item)
    session.flush()
    lib.normalize(item)
    pattern = lib.ensure_pattern(session, actor, item.kuan, item.se, audit)
    if pattern is not None:
        item.pattern_id = pattern.id
    session.flush()
    lib._fill_missing_bases(session)

    registration.status = "registered"
    registration.code = item.code
    registration.library_item_id = item.id
    registration.registered_by = actor.id
    registration.registered_at = utc_now()
    audit.record(session, actor, "pipeline.register", "library_item", item.id, details={"code": item.code})
    _maybe_process_pr(session, registration.pr_item_id, actor, audit)
    session.commit()
    return registration


def skip(session: Session, actor: User, audit: Any, registration_id: str, note: str = "") -> RegistrationTask:
    registration = session.get(RegistrationTask, registration_id)
    if registration is None:
        raise not_found("登记任务")
    if registration.status == "registered":
        raise conflict("REGISTRATION_DONE", "这块砖已经登记过了")
    registration.status = "skipped"
    registration.note = note
    registration.registered_by = actor.id
    audit.record(session, actor, "pipeline.skip", "registration_task", registration.id, details={"note": note})
    _maybe_process_pr(session, registration.pr_item_id, actor, audit)
    session.commit()
    return registration


def _maybe_process_pr(session: Session, pr_item_id: str, actor: User, audit: Any) -> None:
    """这条 PR 下的登记任务全部有了结果，PR 才标记 processed。"""
    rows = session.scalars(select(RegistrationTask).where(RegistrationTask.pr_item_id == pr_item_id)).all()
    if not rows or any(row.status == "pending" for row in rows):
        return
    item = session.get(PRPoolItem, pr_item_id)
    if item is not None and item.status != "processed":
        item.status = "processed"
        item.reviewed_by = actor.id
        item.reviewed_at = utc_now()
        audit.record(session, actor, "pipeline.processed", "pr_pool_item", pr_item_id)


def registration_image_url(registration: RegistrationTask) -> str:
    return f"/api/v1/pipeline/registration-tasks/{registration.id}/image"


def read_registration_image(registration: RegistrationTask) -> tuple[bytes, str]:
    source = workbench.dataset_root() / registration.final_image
    if not source.is_file():
        raise not_found("成品图")
    return source.read_bytes(), "image/png"


def registration_dict(row: RegistrationTask) -> dict[str, Any]:
    return {
        "id": row.id,
        "annotation_task_id": row.annotation_task_id,
        "pr_item_id": row.pr_item_id,
        "image_id": row.image_id,
        "brick_id": row.brick_id,
        "final_shape": row.final_shape,
        "pattern_type": row.pattern_type,
        "worth_cleaning": bool(row.worth_cleaning),
        "width": row.width,
        "height": row.height,
        "status": row.status,
        "code": row.code,
        "library_item_id": row.library_item_id,
        "note": row.note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "registered_at": row.registered_at.isoformat() if row.registered_at else None,
        "image_url": registration_image_url(row),
    }


def annotation_dict(task: AnnotationTask) -> dict[str, Any]:
    return {
        "id": task.id,
        "pr_item_id": task.pr_item_id,
        "task_id": task.task_id,
        "image_id": task.image_id,
        "status": task.status,
        "brick_count": task.brick_count,
        "created_at": task.created_at.isoformat() if task.created_at else None,
        "exported_at": task.exported_at.isoformat() if task.exported_at else None,
        "url": annotation_url(task),
    }
