import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, Response

from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.http import install_exception_handlers, request_middleware
from app.core.logging import configure_logging
from app.core.metrics import MetricsRegistry
from app.core.responses import success
from app.services.execution import BoundedSingleWorker

settings = get_settings()
configure_logging()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    app.state.work_queue.start()
    try:
        from app.services import recognition

        recognition.startup_recovery()
    except Exception:
        logger.exception("识别服务启动恢复失败")
    try:
        yield
    finally:
        await app.state.work_queue.stop()


app = FastAPI(
    title="闽南花砖识别与人工复核系统",
    version="0.1.0",
    docs_url="/api/v1/docs",
    openapi_url="/api/v1/openapi.json",
    redoc_url=None,
    lifespan=lifespan,
)
app.state.metrics = MetricsRegistry()
app.state.work_queue = BoundedSingleWorker(settings.recognition_queue_size)
app.middleware("http")(request_middleware)
install_exception_handlers(app)
app.include_router(api_router)


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str, request: Request) -> Response:
    if full_path == "api" or full_path.startswith("api/"):
        raise AppError(404, "RESOURCE_NOT_FOUND", "API资源不存在")
    index = settings.frontend_dist / "index.html"
    if not index.is_file():
        if not full_path:
            return success(
                {
                    "status": "frontend_not_built",
                    "message": "前端未构建",
                    "api_base": "/api/v1",
                }
            )
        raise AppError(404, "RESOURCE_NOT_FOUND", "前端未构建且请求资源不存在")
    if full_path:
        candidate = (settings.frontend_dist / full_path).resolve()
        if os.path.commonpath([str(settings.frontend_dist), str(candidate)]) == str(
            settings.frontend_dist
        ) and candidate.is_file():
            return FileResponse(candidate)
    return FileResponse(index)