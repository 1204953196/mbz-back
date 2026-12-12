"""知识库检索底座的公共接口。

两个底座（本地 .npy / Milvus）对外暴露同一组方法，
上层（后台资料库、营销助手、答疑路由）只认这个协议，不认具体实现。
D-12：向量检索统一走 RetrievalPort，Milvus 只是可选增强，接口不变。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class KbRetrievalPort(Protocol):
    """按「集合 + active 版本」检索知识库。"""

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """检索片段（RetrievalPort 口径：text / score / metadata）。"""
        ...

    def search_raw(self, query: str, top_k: int, collection: str) -> list[dict]:
        """检索并返回带分数的片段，不做阈值过滤（后台检索测试用）。"""
        ...

    def active_version_no(self, kb_type: str) -> int | None:
        """当前生效版本号；没有生效版本返回 None。"""
        ...

    def active_version(self, kb_type: str) -> dict[str, Any] | None:
        """当前生效版本的元信息。"""
        ...

    def active_index_status(self, kb_type: str) -> dict[str, Any]:
        """生效索引是否可用（后台概览 / 索引健康用）。"""
        ...

    def probe_index(self, kb_type: str) -> dict[str, Any]:
        """探测生效索引能否真正取用（调试台 / 索引健康用）。

        返回 {"available", "reason", "activeVersionNo", "chunkCount"}。
        """
        ...
