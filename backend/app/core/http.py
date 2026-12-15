import logging
import time
import uuid
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.errors import AppError
from app.core.logging import request_id_context
from app.core.responses import failure

logger = logging.getLogger(__name__)


def install_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError) -> JSONResponse:
        return failure(exc)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        fields = [
            {
                "location": [str(part) for part in error.get("loc", ())],
                "message": error.get("msg", "字段无效"),
            }
            for error in exc.errors()
        ]
        return failure(AppError(400, "VALIDATION_ERROR", "请求字段校验失败", {"fields": fields}))

    @app.exception_handler(StarletteHTTPException)
    async def http_error_handler(
        request: Request, exc: StarletteHTTPException
    ) -> JSONResponse:
        if exc.status_code == 404:
            error = AppError(404, "RESOURCE_NOT_FOUND", "资源不存在或不可见")
        elif exc.status_code == 405:
            error = AppError(405, "VALIDATION_ERROR", "请求方法不受支持")
        else:
            error = AppError(exc.status_code, "VALIDATION_ERROR", "HTTP请求无效")
        return failure(error)

    @app.exception_handler(IntegrityError)
    async def integrity_error_handler(request: Request, exc: IntegrityError) -> JSONResponse:
        return failure(AppError(409, "DUPLICATE_CONTENT", "数据唯一性或引用约束冲突"))

    @app.exception_handler(OperationalError)
    async def database_error_handler(request: Request, exc: OperationalError) -> JSONResponse:
        message = str(exc).casefold()
        if "locked" in message or "busy" in message:
            return failure(AppError(503, "DATABASE_BUSY", "数据库繁忙，请稍后重试"))
        logger.error("database operational failure type=%s", type(exc).__name__)
        logger.error(
            "unhandled request failure type=%s method=%s path=%s",
            type(exc).__name__,
            request.method,
            request.url.path,
        )
        logger.exception("unhandled request failure traceback")
        return failure(AppError(500, "INTERNAL_ERROR", "内部服务错误"))

    @app.exception_handler(Exception)
    async def internal_error_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error(
            "unhandled request failure type=%s method=%s path=%s",
            type(exc).__name__,
            request.method,
            request.url.path,
        )
        logger.exception("unhandled request failure traceback")
        return failure(AppError(500, "INTERNAL_ERROR", "内部服务错误"))


async def request_middleware(request: Request, call_next: Any) -> Any:
    supplied = request.headers.get("x-request-id", "")
    try:
        request_id = str(uuid.UUID(supplied)) if supplied else str(uuid.uuid4())
    except ValueError:
        request_id = str(uuid.uuid4())
    token = request_id_context.set(request_id)
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
    except Exception as exc:
        logger.error(
            "unhandled request failure type=%s method=%s path=%s",
            type(exc).__name__,
            request.method,
            request.url.path,
        )
        logger.exception("unhandled request failure traceback")
        response = failure(AppError(500, "INTERNAL_ERROR", "内部服务错误"))
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    if request.url.path.startswith("/api/"):
        # 路由已显式设置 Cache-Control（任意大小写）时保留其语义，否则默认 no-store。
        if not any(
            header_name.casefold() == "cache-control" for header_name in response.headers.keys()
        ):
            response.headers["Cache-Control"] = "no-store"
    route = request.scope.get("route")
    route_path = getattr(route, "path", "unmatched")
    request.app.state.metrics.observe_http(
        route_path, request.method, status, time.perf_counter() - started
    )
    request_id_context.reset(token)
    return response