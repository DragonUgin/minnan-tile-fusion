"""清洗编排服务：把上传字节转为可直接入库/识别的 CleanUpload。

与 :mod:`app.cleaning.pipeline` 的分工：
- ``pipeline.clean_upload`` 只负责纯内存清洗；
- 本服务负责在任务上下文里选择 manual/auto 路径，并把异常稳定地抛出，
  供 TaskService / API 映射成业务错误码。
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any

from app.cleaning.pipeline import CleanUpload, clean_upload
from app.cleaning.v2 import clean_upload_v2
from app.core.config import get_settings


class CleaningService:
    """任务内清洗入口；不直接读写数据库。"""

    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    def _backend_for(self, task_id: str | None) -> str:
        if self.settings.clean_backend == "legacy":
            return "legacy"
        percent = int(getattr(self.settings, "clean_rollout_percent", 100))
        if percent >= 100 or not task_id:
            return "v2"
        if percent <= 0:
            return "legacy"
        bucket = int(hashlib.sha256(str(task_id).encode()).hexdigest()[:8], 16) % 100
        return "v2" if bucket < percent else "legacy"

    def clean_bytes(
        self,
        image_bytes: bytes,
        quad_norm: Sequence[Sequence[float]] | None = None,
        *,
        clean_mode: str = "manual",
        refine: bool = True,
        locate_config: Any = None,
        task_id: str | None = None,
        on_event: Any = None,
    ) -> CleanUpload:
        if self._backend_for(task_id) == "legacy":
            return clean_upload(
                image_bytes,
                quad_norm,
                clean_mode=clean_mode,
                refine=refine,
                locate_config=locate_config,
            )
        return clean_upload_v2(
            image_bytes,
            quad_norm,
            clean_mode=clean_mode,
            refine_radius=10.0,
            locate_config=locate_config,
            on_event=on_event,
        )


cleaning_service = CleaningService()