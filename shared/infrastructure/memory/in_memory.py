"""InMemoryStore：进程内记忆实现（单机演示用，测试友好）。"""

from __future__ import annotations

import time
from typing import Any


class InMemoryStore:
    """带 TTL 的内存键值存储。"""

    def __init__(self) -> None:
        self._data: dict[str, tuple[Any, float | None]] = {}

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        expires_at = time.monotonic() + ttl_seconds if ttl_seconds else None
        self._data[key] = (value, expires_at)

    def get(self, key: str) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires_at = item
        if expires_at is not None and time.monotonic() >= expires_at:
            self._data.pop(key, None)
            return None
        return value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)

    def clear(self) -> None:
        """清空全部记忆。"""
        self._data.clear()

    def __len__(self) -> int:
        return len(self._data)
