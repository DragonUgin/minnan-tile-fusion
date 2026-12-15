import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from app.core.errors import AppError

logger = logging.getLogger(__name__)
T = TypeVar("T")


@dataclass
class _WorkItem:
    operation: Callable[[], Awaitable[Any]]
    future: asyncio.Future[Any]


class BoundedSingleWorker:
    def __init__(self, queue_size: int) -> None:
        self._queue: asyncio.Queue[_WorkItem] = asyncio.Queue(maxsize=queue_size)
        self._worker: asyncio.Task[None] | None = None
        self._closed = False

    def start(self) -> None:
        if self._worker is None or self._worker.done():
            self._closed = False
            self._worker = asyncio.create_task(self._run(), name="recognition-worker")

    async def stop(self) -> None:
        self._closed = True
        if self._worker is not None:
            self._worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._worker
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if not item.future.done():
                item.future.set_exception(AppError(503, "QUEUE_CLOSED", "服务正在停止，任务尚未执行"))
            self._queue.task_done()

    async def submit(self, operation: Callable[[], Awaitable[T]]) -> T:
        if self._closed:
            raise AppError(503, "QUEUE_CLOSED", "任务执行器不可用")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()
        try:
            self._queue.put_nowait(_WorkItem(operation, future))
        except asyncio.QueueFull as exc:
            raise AppError(503, "REVIEW_CAPACITY_EXCEEDED", "有界任务队列已满") from exc
        return await future

    def submit_background(self, operation: Callable[[], Awaitable[Any]]) -> None:
        """入队但不等待结果；异常由 done-callback 消费，避免未取回警告。"""
        if self._closed:
            raise AppError(503, "QUEUE_CLOSED", "任务执行器不可用")
        loop = asyncio.get_running_loop()
        future: asyncio.Future[Any] = loop.create_future()

        def _consume(result: asyncio.Future[Any]) -> None:
            if result.cancelled():
                return
            error = result.exception()
            if error is not None:
                logger.exception("后台任务执行失败", exc_info=error)

        future.add_done_callback(_consume)
        try:
            self._queue.put_nowait(_WorkItem(operation, future))
        except asyncio.QueueFull as exc:
            raise AppError(503, "REVIEW_CAPACITY_EXCEEDED", "有界任务队列已满") from exc

    @property
    def backlog(self) -> int:
        return self._queue.qsize()

    async def _run(self) -> None:
        while True:
            item = await self._queue.get()
            try:
                if not item.future.cancelled():
                    item.future.set_result(await item.operation())
            except asyncio.CancelledError:
                if not item.future.done():
                    item.future.cancel()
                raise
            except Exception as exc:
                if not item.future.done():
                    item.future.set_exception(exc)
            finally:
                self._queue.task_done()