"""按 context 隔离的工具注册表（预留，不被业务耦合）。

工具注册不跨 context 共享：每个 context 只能看到自己注册的具名工具。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


class ToolRegistry:
    """context 隔离的工具注册表。"""

    def __init__(self) -> None:
        self._tools: dict[str, dict[str, Callable[..., Any]]] = {}

    def register(self, context: str, name: str, tool: Callable[..., Any]) -> None:
        """在指定 context 下注册一个具名工具。"""
        self._tools.setdefault(context, {})[name] = tool

    def get(self, context: str, name: str) -> Callable[..., Any] | None:
        """取指定 context 下的工具，不存在返回 None。"""
        return self._tools.get(context, {}).get(name)

    def list_tools(self, context: str) -> list[str]:
        """列出指定 context 下的工具名。"""
        return sorted(self._tools.get(context, {}))

    def clear(self, context: str | None = None) -> None:
        """清空某个 context 或全部工具。"""
        if context is None:
            self._tools.clear()
        else:
            self._tools.pop(context, None)


#: 全局默认注册表
default_registry = ToolRegistry()
