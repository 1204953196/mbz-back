"""异步任务注册表与后台线程执行器。

任务进度放进程内存（契约里没有 kbt_ 任务表，重启即失效；如需持久化需先改 DDL）。
向量化是慢操作，放线程池，接口立即返回 taskId 供前端轮询。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from contexts.admin_console.domain.constants import TASK_PENDING
from contexts.admin_console.domain.models import TaskState
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import new_kb_task_id
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class InMemoryTaskRegistry:
    """进程内任务表。"""

    def __init__(self) -> None:
        self._tasks: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, *, kb_type: str, document_id: str | None) -> TaskState:
        now = utcnow()
        task_id = new_kb_task_id()
        payload = {
            "task_id": task_id,
            "kb_type": kb_type,
            "document_id": document_id,
            "status": TASK_PENDING,
            "stage": "uploaded",
            "percent": 0,
            "error_message": None,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._tasks[task_id] = payload
        return TaskState(**payload)

    def get(self, task_id: str) -> TaskState | None:
        with self._lock:
            payload = self._tasks.get(task_id)
        return TaskState(**payload) if payload is not None else None

    def update(self, task_id: str, **fields: Any) -> TaskState | None:
        with self._lock:
            payload = self._tasks.get(task_id)
            if payload is None:
                return None
            for key, value in fields.items():
                if value is None and key not in payload:
                    continue
                payload[key] = value
            payload["updated_at"] = utcnow()
            return TaskState(**payload)


class ThreadBackgroundRunner:
    """线程池执行器（向量化 / 建库等慢操作）。"""

    def __init__(self, max_workers: int = 2) -> None:
        self._executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="kb-task")

    def submit(self, func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        self._executor.submit(self._guard, func, *args, **kwargs)

    @staticmethod
    def _guard(func: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        try:
            func(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - 后台任务异常不能炸掉线程池
            logger.error(
                "event=kb_background_task_failed",
                task=getattr(func, "__name__", "unknown"),
                error_type=type(exc).__name__,
                error=str(exc)[:200],
            )
