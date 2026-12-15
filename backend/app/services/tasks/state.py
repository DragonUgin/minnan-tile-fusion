"""识别任务的状态校验、并发锁与状态迁移原语。"""

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.errors import conflict, forbidden, not_found
from app.core.security import utc_now
from app.models import AssetVersion, RecognitionAttempt, RecognitionTask, User

from .constants import _ACTIVE_ATTEMPT_STATUSES


def get_task_for_actor(
    session: Session, actor: User, task_id: str, review: bool = False
) -> RecognitionTask:
    """按角色可见性获取任务，无权限时按不存在处理。"""
    task = session.get(RecognitionTask, task_id)
    if task is None:
        raise not_found("任务")
    if actor.role == "admin":
        return task
    if review:
        if actor.role == "reviewer" and task.assignee_user_id == actor.id:
            return task
    elif (
        (actor.role == "reviewer" and task.assignee_user_id == actor.id)
        or (actor.role == "user" and task.owner_user_id == actor.id)
    ):
        return task
    raise not_found("任务")


def _task_by_key(session: Session, owner_id: str, key: str) -> RecognitionTask | None:
    """按所有者与幂等键查询任务。"""
    return session.scalar(
        select(RecognitionTask).where(
            RecognitionTask.owner_user_id == owner_id,
            RecognitionTask.idempotency_key == key,
        )
    )


def _task_by_content(session: Session, owner_id: str, sha256: str) -> RecognitionTask | None:
    """按所有者与内容摘要查询最早创建的任务。"""
    return session.scalar(
        select(RecognitionTask)
        .where(
            RecognitionTask.owner_user_id == owner_id,
            RecognitionTask.content_sha256 == sha256,
        )
        .order_by(RecognitionTask.created_at.asc(), RecognitionTask.id.asc())
    )


def _active_attempt_ids(session: Session, task_id: str) -> list[str]:
    """返回任务当前处于活动状态的识别 attempt 标识。"""
    return list(
        session.scalars(
            select(RecognitionAttempt.id).where(
                RecognitionAttempt.task_id == task_id,
                RecognitionAttempt.status.in_(_ACTIVE_ATTEMPT_STATUSES),
            )
        ).all()
    )


def _root_version(session: Session, task_id: str) -> AssetVersion:
    """获取任务的根资产版本，缺失时视为状态冲突。"""
    version = session.scalar(
        select(AssetVersion).where(
            AssetVersion.task_id == task_id,
            AssetVersion.version_no == 1,
            AssetVersion.parent_version_id.is_(None),
        )
    )
    if version is None:
        raise conflict("TASK_STATE_CONFLICT", "任务缺少根资产版本")
    return version


def _is_revision_lineage(
    session: Session, attempt: RecognitionAttempt, root_version_id: str
) -> bool:
    """沿父链判断 attempt 是否属于修订谱系。"""
    current: RecognitionAttempt | None = attempt
    seen: set[str] = set()
    while current is not None and current.id not in seen:
        seen.add(current.id)
        if current.trigger_type == "explicit_reidentify":
            return True
        if current.trigger_type == "initial":
            return False
        if current.parent_attempt_id is None:
            break
        current = session.get(RecognitionAttempt, current.parent_attempt_id)
    return attempt.input_asset_version_id != root_version_id


def _active_reviewer(session: Session, user_id: str | None) -> User | None:
    """返回仍处于启用状态的复核员，否则返回 None。"""
    if user_id is None:
        return None
    reviewer = session.get(User, user_id)
    if reviewer is None or reviewer.role != "reviewer" or reviewer.status != "active":
        return None
    return reviewer


def _retry_return_status(
    session: Session,
    task: RecognitionTask,
    failed: RecognitionAttempt,
    revision: bool,
) -> str | None:
    """计算重试完成后的复核回归状态。"""
    if not revision:
        return None
    creation = (failed.diagnostics_json or {}).get("creation") or {}
    if creation.get("revision_return_status") == "REVIEWING" and _active_reviewer(
        session, task.assignee_user_id
    ):
        return "REVIEWING"
    return "REVIEW_QUEUED"


def _check_lock(task: RecognitionTask, expected: int) -> None:
    """校验任务乐观锁版本。"""
    if task.lock_version != expected:
        raise conflict(
            "LOCK_VERSION_CONFLICT",
            "任务锁版本已变化",
            {"expected_lock_version": expected, "current_lock_version": task.lock_version},
        )


def _require_status(task: RecognitionTask, allowed: set[str]) -> None:
    """校验任务当前状态是否允许该操作。"""
    if task.status not in allowed:
        raise conflict(
            "TASK_STATE_CONFLICT",
            "任务当前状态不允许该操作",
            {"current_status": task.status},
        )


def _require_role(actor: User, allowed: set[str]) -> None:
    """校验操作者角色。"""
    if actor.role not in allowed:
        raise forbidden()


def _transition_task(
    session: Session,
    task_id: str,
    expected_lock_version: int,
    allowed_statuses: set[str],
    values: dict[str, Any],
) -> RecognitionTask:
    """以乐观锁方式原子迁移任务状态。"""
    result = session.execute(
        update(RecognitionTask)
        .where(
            RecognitionTask.id == task_id,
            RecognitionTask.lock_version == expected_lock_version,
            RecognitionTask.status.in_(tuple(allowed_statuses)),
        )
        .values(
            **values,
            lock_version=expected_lock_version + 1,
            updated_at=utc_now(),
        )
    )
    if result.rowcount != 1:
        session.expire_all()
        task = session.get(RecognitionTask, task_id)
        if task is None:
            raise not_found("任务")
        _check_lock(task, expected_lock_version)
        _require_status(task, allowed_statuses)
        raise conflict("TASK_STATE_CONFLICT", "任务状态发生并发竞争")
    session.expire_all()
    task = session.get(RecognitionTask, task_id)
    if task is None:
        raise not_found("任务")
    return task