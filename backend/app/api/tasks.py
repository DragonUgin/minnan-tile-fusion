import asyncio
import json
from functools import lru_cache
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Header,
    Query,
    Request,
    Response,
    UploadFile,
)

from app.api.deps import (
    Authenticated,
    Database,
    Principal,
    get_audit_service,
    get_idempotency_service,
    get_storage,
    require_roles,
)
from app.core.errors import AppError, bad_request
from app.core.responses import operation_success, success
from app.schemas.tasks import (
    MAX_PAGE,
    MAX_PAGE_SIZE,
    AssignTaskRequest,
    ReidentifyTaskRequest,
    TaskLockRequest,
    TaskStatus,
)
from app.services.idempotency import OperationResult
from app.services.tasks import TaskService

router = APIRouter(prefix="/tasks", tags=["tasks"])
TaskCreator = Annotated[Principal, Depends(require_roles("user", "admin"))]


@lru_cache(maxsize=1)
def get_task_service() -> TaskService:
    return TaskService(get_storage(), get_audit_service(), get_idempotency_service())


TaskServiceDependency = Annotated[TaskService, Depends(get_task_service)]
IdempotencyHeader = Annotated[str, Header(..., alias="Idempotency-Key")]


async def _dispatch_recognition(request: Request, attempt_id: str) -> None:
    from app.services import recognition

    await request.app.state.work_queue.submit(lambda: recognition.recognize(attempt_id))


def _start_auto_cleaning(request: Request, service: TaskService, actor_id: str, task_id: str) -> None:
    """把 auto 清洗 + 识别放到后台 worker，上传请求立即返回。"""

    async def job() -> None:
        from app.services import recognition

        attempt_id = await asyncio.to_thread(service.clean_and_recognize, task_id, actor_id)
        if attempt_id:
            await recognition.recognize(attempt_id)

    try:
        request.app.state.work_queue.submit_background(job)
    except Exception as exc:
        code = exc.code if isinstance(exc, AppError) else "INTERNAL_ERROR"
        service.fail_auto_clean(task_id, actor_id, "failed", code, "清洗队列不可用")


async def _run_and_refresh(
    request: Request,
    session: Database,
    service: TaskService,
    actor,
    task_id: str,
    attempt_id: str,
    operation: str | None = None,
    key: str | None = None,
    status_code: int = 200,
) -> dict:
    try:
        await _dispatch_recognition(request, attempt_id)
    except Exception as exc:
        code = exc.code if isinstance(exc, AppError) else "INTERNAL_ERROR"
        service.fail_active_attempt(session, actor, attempt_id, code)
    return service.finalize_recognition(
        session,
        actor,
        task_id,
        attempt_id,
        operation=operation,
        key=key,
        status_code=status_code,
    )


def _parse_quad(raw: str | None) -> list[list[float]] | None:
    """解析前端画布提交的 0..1 归一化四角；缺省表示不做清洗。"""
    if raw is None or not raw.strip():
        return None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise bad_request("CLEANING_INVALID", "quad 必须是 JSON 数组") from exc
    if not isinstance(value, list) or len(value) != 4:
        raise bad_request("CLEANING_INVALID", "quad 必须正好包含 4 个 [x, y] 点")
    points: list[list[float]] = []
    for point in value:
        if (
            not isinstance(point, (list, tuple))
            or len(point) != 2
            or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in point)
        ):
            raise bad_request("CLEANING_INVALID", "quad 每个点必须是 [x, y] 数值对")
        points.append([float(point[0]), float(point[1])])
    return points


def _parse_clean_mode(raw: str | None, quad: list[list[float]] | None) -> str:
    """解析清洗模式；未显式提供时按旧客户端行为推导。"""
    if raw is None or not raw.strip():
        return "manual" if quad is not None else "none"
    value = raw.strip().lower()
    if value not in {"auto", "manual", "none"}:
        raise bad_request("CLEANING_INVALID", "clean_mode 必须是 auto、manual 或 none")
    if value == "manual" and quad is None:
        raise bad_request("CLEANING_INVALID", "manual 模式必须提供 quad")
    return value


@router.post("")
async def create_task(
    request: Request,
    file: Annotated[UploadFile, File(...)],
    actor: TaskCreator,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
    client_metadata: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    quad: Annotated[str | None, Form()] = None,
    clean_mode: Annotated[str | None, Form()] = None,
) -> Response:
    parsed_quad = _parse_quad(quad)
    result = service.create(
        session,
        actor.user,
        file.file,
        file.filename,
        client_metadata,
        idempotency_key,
        description=description,
        quad=parsed_quad,
        clean_mode=_parse_clean_mode(clean_mode, parsed_quad),
    )
    data = result.data
    if (
        result.status_code == 201
        and not result.replay
        and data.get("status") == "UPLOADED"
        and data.get("clean_status") == "pending"
    ):
        _start_auto_cleaning(request, service, actor.user.id, data["task_id"])
    if result.attempt_id:
        data = await _run_and_refresh(
            request,
            session,
            service,
            actor.user,
            data["task_id"],
            result.attempt_id,
        )
        data.update(
            {
                "deduplicated": False,
                "duplicate_of_task_id": None,
                "requested_payload_applied": True,
            }
        )
    headers = {"Idempotent-Replay": "true"} if result.replay else None
    return success(data, result.status_code, headers)


@router.get("")
def list_tasks(
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    task_id: UUID | None = None,
    status: TaskStatus | None = None,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
) -> Response:
    return success(
        service.list_tasks(
            session,
            actor.user,
            str(task_id) if task_id else None,
            status,
            page,
            page_size,
        )
    )


@router.get("/{task_id}")
def get_task(
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
) -> Response:
    return success(service.get_task(session, actor.user, str(task_id)))


@router.get("/{task_id}/cleaning")
def get_cleaning(
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
) -> Response:
    return success(service.get_cleaning(session, actor.user, str(task_id)))


@router.post("/{task_id}/cleaning/retry")
async def retry_cleaning(
    request: Request,
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    clean_mode: Annotated[str, Form()] = "auto",
) -> Response:
    data = service.retry_cleaning(
        session, actor.user, str(task_id), clean_mode=clean_mode
    )
    _start_auto_cleaning(request, service, actor.user.id, str(task_id))
    return success(data, 202)


@router.get("/{task_id}/attempts")
def list_attempts(
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
) -> Response:
    return success(
        service.list_attempts(session, actor.user, str(task_id), page, page_size)
    )


@router.get("/{task_id}/attempts/{attempt_id}")
def get_attempt(
    task_id: UUID,
    attempt_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
) -> Response:
    return success(
        service.get_attempt(session, actor.user, str(task_id), str(attempt_id))
    )


@router.get("/{task_id}/versions")
def list_versions(
    task_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    page: int = Query(1, ge=1, le=MAX_PAGE),
    page_size: int = Query(20, ge=1, le=MAX_PAGE_SIZE),
) -> Response:
    return success(
        service.list_versions(session, actor.user, str(task_id), page, page_size)
    )


@router.get("/{task_id}/versions/{version_id}")
def get_version(
    task_id: UUID,
    version_id: UUID,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
) -> Response:
    return success(
        service.get_version(session, actor.user, str(task_id), str(version_id))
    )


@router.post("/{task_id}/assign")
def assign_task(
    task_id: UUID,
    payload: AssignTaskRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.assign(
            session,
            actor.user,
            str(task_id),
            str(payload.reviewer_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/{task_id}/release")
def release_task(
    task_id: UUID,
    payload: TaskLockRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.release(
            session,
            actor.user,
            str(task_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/{task_id}/cancel")
def cancel_task(
    task_id: UUID,
    payload: TaskLockRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.cancel(
            session,
            actor.user,
            str(task_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/{task_id}/retry")
async def retry_task(
    request: Request,
    task_id: UUID,
    payload: TaskLockRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    result = service.retry(
        session,
        actor.user,
        str(task_id),
        payload.expected_lock_version,
        idempotency_key,
    )
    if not result.replay and result.data.get("attempt_id"):
        data = await _run_and_refresh(
            request,
            session,
            service,
            actor.user,
            str(task_id),
            result.data["attempt_id"],
            operation="task_retry",
            key=idempotency_key,
            status_code=result.status_code,
        )
        result = OperationResult(data, result.status_code)
    return operation_success(result)


@router.post("/{task_id}/archive")
def archive_task(
    task_id: UUID,
    payload: TaskLockRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    return operation_success(
        service.archive(
            session,
            actor.user,
            str(task_id),
            payload.expected_lock_version,
            idempotency_key,
        )
    )


@router.post("/{task_id}/reidentify")
async def reidentify_task(
    request: Request,
    task_id: UUID,
    payload: ReidentifyTaskRequest,
    actor: Authenticated,
    session: Database,
    service: TaskServiceDependency,
    idempotency_key: IdempotencyHeader,
) -> Response:
    result = service.reidentify(
        session,
        actor.user,
        str(task_id),
        str(payload.asset_version_id),
        str(payload.parent_attempt_id),
        payload.expected_lock_version,
        idempotency_key,
    )
    if not result.replay and result.data.get("attempt_id"):
        data = await _run_and_refresh(
            request,
            session,
            service,
            actor.user,
            str(task_id),
            result.data["attempt_id"],
            operation="task_reidentify",
            key=idempotency_key,
            status_code=result.status_code,
        )
        result = OperationResult(data, result.status_code)
    return operation_success(result)