"""学情归因专用的小型 TTL 缓存。

缓存只保存章节统计到建议文本的映射，不保存学生信息。使用进程内实现是为了
保持模块独立，不修改共享缓存设施；多进程部署时各进程各自缓存，语义仍然正确。
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from threading import RLock
from time import monotonic


class ReasonCache:
    """线程安全、容量受限的 TTL + LRU 缓存。

    每次访问会删除已过期条目；写入达到上限时优先淘汰最久未使用的条目。
    容量限制用于防止长期运行后缓存无限增长。
    """

    def __init__(
        self,
        *,
        ttl: float = 60.0,
        max_size: int = 500,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if ttl <= 0:
            raise ValueError("缓存 TTL 必须大于 0")
        if max_size <= 0:
            raise ValueError("缓存容量必须大于 0")
        self.ttl = float(ttl)
        self.max_size = int(max_size)
        self.clock = clock
        self.data: OrderedDict[str, tuple[float, str]] = OrderedDict()
        self.lock = RLock()

    def get(self, key: str) -> str | None:
        """读取未过期内容，并把命中项移动到 LRU 队尾。"""
        with self.lock:
            item = self.data.get(key)
            if item is None:
                return None
            expire_at, value = item
            if expire_at <= self.clock():
                del self.data[key]
                return None
            self.data.move_to_end(key)
            return value

    def put(self, key: str, value: str) -> None:
        """写入内容；容量满时淘汰最久未使用的一项。"""
        with self.lock:
            if key in self.data:
                del self.data[key]
            while len(self.data) >= self.max_size:
                self.data.popitem(last=False)
            self.data[key] = (self.clock() + self.ttl, value)
