"""多砖标注工作台接入：原样运行 ``app.annotation_workbench.server``（vendor 的独立工具）。

这里不重写工作台的任何功能，只做三件接入的事：
1. 把工作台的数据目录指到产品存储（``<storage>/annotation``），而不是工具自己的 ``data/``；
2. 在产品进程内用后台线程把工作台跑在 127.0.0.1 的空闲端口上，由 FastAPI 鉴权后反向代理；
3. 把识别任务的原图登记成工作台里的一张图（``at_<标注任务id>``），工作台按 ``?image_id=`` 打开。
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from http.client import HTTPConnection
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from app.annotation_workbench import server as wb

logger = logging.getLogger(__name__)

_server: Any = None
_port: int | None = None
_lock = threading.Lock()


def configure(storage_root: Path) -> None:
    data = Path(storage_root) / "annotation"
    wb.DATA_DIR = data
    wb.UPLOAD_DIR = data / "uploads"
    wb.PREVIEW_DIR = data / "previews"
    wb.DRAFT_DIR = data / "drafts"
    wb.RUNS_DIR = data / "runs"
    wb.EXPORT_DIR = data / "dataset"
    for folder in (wb.UPLOAD_DIR, wb.PREVIEW_DIR, wb.DRAFT_DIR, wb.RUNS_DIR, wb.EXPORT_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def start(settings: Any) -> int:
    """在产品进程内启动工作台（幂等），返回实际监听端口。"""
    global _server, _port
    with _lock:
        if _server is not None:
            return int(_port)
        configure(settings.storage_root)
        base = int(getattr(settings, "annotation_port", 8796) or 8796)
        last_error: OSError | None = None
        for port in range(base, base + 20):
            try:
                server = wb.ThreadingHTTPServer(("127.0.0.1", port), wb.Handler)
            except OSError as exc:  # 端口被占就顺延
                last_error = exc
                continue
            thread = threading.Thread(target=server.serve_forever, name="annotation-workbench", daemon=True)
            thread.start()
            _server, _port = server, port
            logger.info("多砖标注工作台已启动：127.0.0.1:%s", port)
            return port
        raise RuntimeError(f"多砖标注工作台无法启动：{last_error}")


def proxy(method: str, path: str, body: bytes | None, content_type: str | None) -> tuple[int, str, bytes]:
    """把一个请求原样转给工作台。"""
    if _server is None:
        raise RuntimeError("多砖标注工作台尚未启动")
    connection = HTTPConnection("127.0.0.1", int(_port), timeout=600)
    headers = {"Content-Type": content_type} if content_type and body else {}
    connection.request(method, path, body=body, headers=headers)
    response = connection.getresponse()
    data = response.read()
    ctype = response.getheader("Content-Type") or "application/octet-stream"
    connection.close()
    return response.status, ctype, data


def image_id_for(annotation_task_id: str) -> str:
    return f"at_{annotation_task_id}"


def _sidecar(image_id: str) -> Path:
    return wb.UPLOAD_DIR / f"{image_id}.json"


def register_image(image_id: str, source: Path, name: str) -> dict[str, Any]:
    """把一张产品原图登记到工作台（幂等）。重启后靠 uploads/<id>.json 恢复，不依赖内存。"""
    wb.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    with wb.LOCK:
        existing = wb.FILES.get(image_id)
    if existing and existing["path"].is_file() and _sidecar(image_id).is_file():
        return existing
    raw = Path(source).read_bytes()
    image = ImageOps.exif_transpose(Image.open(source)).convert("RGB")
    path = wb.UPLOAD_DIR / f"{image_id}.png"
    image.save(path, "PNG")
    item = {
        "path": path,
        "name": name,
        "width": image.width,
        "height": image.height,
        "sha256": hashlib.sha256(raw).hexdigest(),
    }
    _sidecar(image_id).write_text(json.dumps({**item, "path": str(path)}, ensure_ascii=False), encoding="utf-8")
    with wb.LOCK:
        wb.FILES[image_id] = item
    return item


def ensure_image(image_id: str) -> bool:
    """工作台按 image_id 取图前调用：内存里没有就从 sidecar 恢复。"""
    with wb.LOCK:
        item = wb.FILES.get(image_id)
    if item and item["path"].is_file():
        return True
    sidecar = _sidecar(image_id)
    if not sidecar.is_file():
        return False
    data = json.loads(sidecar.read_text(encoding="utf-8"))
    path = Path(data["path"])
    if not path.is_file():
        return False
    restored = {**data, "path": path}
    with wb.LOCK:
        wb.FILES[image_id] = restored
    return True


def dataset_root() -> Path:
    return wb.EXPORT_DIR


def read_annotation(image_id: str) -> dict[str, Any] | None:
    path = wb.EXPORT_DIR / "annotations" / f"{image_id}.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
