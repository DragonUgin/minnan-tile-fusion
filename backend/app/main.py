import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse, Response

from app.api.deps import Database, get_principal
from app.api.router import api_router
from app.core.config import get_settings
from app.core.errors import AppError, forbidden
from app.core.http import install_exception_handlers, request_middleware
from app.core.logging import configure_logging
from app.core.metrics import MetricsRegistry
from app.services import annotation as workbench
from app.services import pipeline as pipeline_service
from app.services.auth import Principal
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
        from app.services import library as library_service

        library_service.auto_import_if_empty(settings)
    except Exception:
        logger.exception("花砖库启动导入失败")
    try:
        workbench.start(settings)
    except Exception:
        logger.exception("多砖标注工作台启动失败")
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


@app.get("/app", include_in_schema=False)
@app.get("/app/pc", include_in_schema=False)
@app.get("/app/mobile", include_in_schema=False)
@app.get("/app/{full_path:path}", include_in_schema=False)
def legacy_app_redirect(full_path: str = "") -> Response:
    """旧版用户端页面已下线：旧链接统一跳转到新入口端。"""
    return RedirectResponse("/", status_code=307)


def _portal_file(name: str) -> FileResponse:
    path = settings.portal_dist / name
    if not path.is_file():
        raise AppError(404, "RESOURCE_NOT_FOUND", f"入口端资源不存在：{name}")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/portal/static/{file_path:path}", include_in_schema=False)
def portal_static(file_path: str) -> FileResponse:
    target = (settings.portal_dist / "static" / file_path).resolve()
    static_root = (settings.portal_dist / "static").resolve()
    if static_root not in target.parents or not target.is_file():
        raise AppError(404, "RESOURCE_NOT_FOUND", "静态资源不存在")
    return FileResponse(target, headers={"Cache-Control": "no-cache"})


@app.get("/user", include_in_schema=False)
def portal_user() -> FileResponse:
    """用户识别端（由入口端登录后进入）。"""
    return _portal_file("user.html")


@app.get("/user/{full_path:path}", include_in_schema=False)
def portal_user_spa(full_path: str) -> FileResponse:
    return _portal_file("user.html")


@app.get("/admin", include_in_schema=False)
def admin_app() -> FileResponse:
    """管理后台端（由入口端以管理员账号登录后进入）。"""
    return _portal_file("admin.html")


@app.get("/admin/{full_path:path}", include_in_schema=False)
def portal_admin_spa(full_path: str) -> FileResponse:
    return _portal_file("admin.html")


def _staff_only(principal: Principal) -> None:
    if principal.user.role not in ("admin", "reviewer"):
        raise forbidden()


@app.get("/annotate", include_in_schema=False)
def annotate_page(request: Request, principal: Annotated[Principal, Depends(get_principal)]) -> Response:
    """多砖标注工作台（独立整页，仅管理后台角色）。?image_id= 打开生产线登记好的原图。"""
    _staff_only(principal)
    image_id = request.query_params.get("image_id")
    if image_id:
        workbench.ensure_image(image_id)
    status, ctype, body = workbench.proxy("GET", "/annotate", None, None)
    return Response(body, status_code=status, media_type=ctype.split(";")[0])


@app.api_route(
    "/annotate/{path:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    include_in_schema=False,
)
async def annotate_proxy(
    path: str,
    request: Request,
    principal: Annotated[Principal, Depends(get_principal)],
    session: Database,
) -> Response:
    """鉴权后把请求原样转给进程内的工作台；正式导出成功时衔接到登记流程。"""
    _staff_only(principal)
    query = request.url.query
    target = f"/annotate/{path}" + (f"?{query}" if query else "")
    body = await request.body()
    image_id = request.query_params.get("image_id")
    if not image_id and body:
        try:
            image_id = (json.loads(body) or {}).get("image_id")
        except ValueError:
            image_id = None
    if image_id:
        workbench.ensure_image(str(image_id))
    status, ctype, data = workbench.proxy(request.method, target, body or None, request.headers.get("content-type"))
    if status == 200 and request.method == "POST" and path == "api/export":
        try:
            payload = json.loads(data)
            result = pipeline_service.on_exported(session, str(payload.get("image_id") or ""))
            if result:
                payload["pipeline"] = f"已转入登记 {result['bricks']} 块（新登记任务 {result['created']} 个）"
                data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except Exception:
            session.rollback()
            logger.exception("标注导出后衔接登记失败")
    return Response(data, status_code=status, media_type=ctype.split(";")[0])


@app.get("/", include_in_schema=False)
def root_user_app() -> FileResponse:
    """入口端：注册 / 登录，按账号角色分流到用户端或管理后台。"""
    return _portal_file("index.html")


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str, request: Request) -> Response:
    """未匹配路径统一 404（入口端只挂在 /、/user、/admin）。"""
    if full_path == "api" or full_path.startswith("api/"):
        raise AppError(404, "RESOURCE_NOT_FOUND", "API资源不存在")
    raise AppError(404, "RESOURCE_NOT_FOUND", "资源不存在")
