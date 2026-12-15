import ipaddress
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.api.deps import Admin, Database, get_monitoring_service
from app.core.errors import forbidden
from app.core.responses import success
from app.services.monitoring import MonitoringService

router = APIRouter(tags=["monitoring", "audit"])


def loopback_only(request: Request) -> None:
    if request.client is None:
        raise forbidden()
    try:
        address = ipaddress.ip_address(request.client.host)
    except ValueError as exc:
        raise forbidden() from exc
    if not address.is_loopback:
        raise forbidden()


@router.get("/monitoring/live")
def live(request: Request) -> Response:
    loopback_only(request)
    return success({"status": "live"})


@router.get("/monitoring/ready")
def ready(
    request: Request,
    session: Database,
    service: Annotated[MonitoringService, Depends(get_monitoring_service)],
) -> Response:
    loopback_only(request)
    return success(service.ready(session))


@router.get("/monitoring/overview")
def overview(
    request: Request,
    admin: Admin,
    session: Database,
    service: Annotated[MonitoringService, Depends(get_monitoring_service)],
) -> Response:
    return success(service.overview(session, request.app.state.work_queue.backlog))


@router.get("/monitoring/metrics")
def metrics(
    request: Request,
    admin: Admin,
    session: Database,
    service: Annotated[MonitoringService, Depends(get_monitoring_service)],
) -> Response:
    return success(
        {
            **request.app.state.metrics.snapshot(),
            "recognition_duration": service.recognition_metrics(session),
            "empty_when_no_samples": True,
        }
    )


@router.get("/monitoring/series")
def monitoring_series(
    admin: Admin,
    session: Database,
    service: Annotated[MonitoringService, Depends(get_monitoring_service)],
    days: int = Query(30, ge=1, le=180),
) -> Response:
    return success(service.series(session, days))


@router.get("/audit-logs")
def audit_logs(
    admin: Admin,
    session: Database,
    service: Annotated[MonitoringService, Depends(get_monitoring_service)],
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    actor_user_id: UUID | None = None,
    resource_type: str | None = Query(None, max_length=64),
    resource_id: UUID | None = None,
    action: str | None = Query(None, max_length=64),
    result: Literal["success", "denied", "failure"] | None = None,
    request_id: UUID | None = None,
    from_time: datetime | None = None,
    to_time: datetime | None = None,
) -> Response:
    filters = {
        "actor_user_id": str(actor_user_id) if actor_user_id else None,
        "resource_type": resource_type,
        "resource_id": str(resource_id) if resource_id else None,
        "action": action,
        "result": result,
        "request_id": str(request_id) if request_id else None,
        "from_time": from_time,
        "to_time": to_time,
    }
    return success(service.audit_logs(session, page, page_size, filters))