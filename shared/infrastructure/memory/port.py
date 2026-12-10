"""记忆端口：短期会话状态存储（带 TTL）。"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class MemoryPort(Protocol):
    """记忆存储端口。"""

    def set(self, key: str, value: Any, ttl_seconds: int | None = None) -> None:
        """写入一条记忆，可选 TTL（秒）。"""
        ...

    def get(self, key: str) -> Any | None:
        """读取一条记忆，不存在或已过期返回 None。"""
        ...

    def delete(self, key: str) -> None:
        """删除一条记忆。"""
        ...
