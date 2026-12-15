from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import Authenticated, Database, Principal, require_roles
from app.core.errors import bad_request, forbidden, not_found
from app.core.responses import success
from app.core.security import isoformat, utc_now
from app.models import PRPoolItem, RecognitionTask
from app.schemas.pr_pool import PRPoolCreateRequest, PRPoolReviewRequest

router = APIRouter(prefix="/pr-pool", tags=["pr-pool"])
AdminActor = Annotated[Principal, Depends(require_roles("admin", "reviewer"))]


def _pr_dict(item: PRPoolItem) -> dict:
    return {
        "id": item.id,
        "task_id": item.task_id,
        "user_id": item.user_id,
        "candidate_pattern_id": item.candidate_pattern_id,
        "match_level": item.match_level,
        "user_label": item.user_label,
        "note": item.note,
        "status": item.status,
        "reviewed_by": item.reviewed_by,
        "reviewed_at": isoformat(item.reviewed_at),
        "created_at": isoformat(item.created_at),
    }


@router.post("")
def create_pr_item(
    payload: PRPoolCreateRequest,
    actor: Authenticated,
    session: Database,
) -> Response:
    with session.begin():
        task = session.get(RecognitionTask, str(payload.task_id))
        if task is None:
            raise not_found("任务")
        if actor.user.role == "user" and task.owner_user_id != actor.user.id:
            raise forbidden()
        item = PRPoolItem(
            task_id=task.id,
            user_id=actor.user.id,
            candidate_pattern_id=str(payload.candidate_pattern_id)
            if payload.candidate_pattern_id
            else None,
            match_level=payload.match_level,
            user_label=payload.user_label,
            note=payload.note,
        )
        session.add(item)
        session.flush()
    return success(_pr_dict(item), 201)


@router.get("")
def list_pr_items(
    actor: AdminActor,
    session: Database,
    status: Literal["pending", "accepted", "rejected"] | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    from sqlalchemy import func, select

    statement = select(PRPoolItem)
    if status:
        statement = statement.where(PRPoolItem.status == status)
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    items = session.scalars(
        statement.order_by(PRPoolItem.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return success(
        {
            "items": [_pr_dict(item) for item in items],
            "total": total,
            "page": page,
            "page_size": page_size,
        }
    )


@router.get("/mine")
def my_pr_items(
    actor: Authenticated,
    session: Database,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
) -> Response:
    """当前用户自己提交过的标记（用于“低摩擦提交后可回看”）。"""
    from sqlalchemy import func, select

    statement = select(PRPoolItem).where(PRPoolItem.user_id == actor.user.id)
    total = session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    items = session.scalars(
        statement.order_by(PRPoolItem.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return success(
        {"items": [_pr_dict(item) for item in items], "total": total, "page": page, "page_size": page_size}
    )


@router.post("/{item_id}/review")
def review_pr_item(
    item_id: UUID,
    payload: PRPoolReviewRequest,
    actor: AdminActor,
    session: Database,
) -> Response:
    with session.begin():
        item = session.get(PRPoolItem, str(item_id))
        if item is None:
            raise not_found("PR 条目")
        if item.status != "pending":
            raise bad_request("PR_STATE_CONFLICT", "该 PR 条目已处理")
        item.status = payload.status
        item.note = payload.note if payload.note is not None else item.note
        item.reviewed_by = actor.user.id
        item.reviewed_at = utc_now()
    return success(_pr_dict(item))