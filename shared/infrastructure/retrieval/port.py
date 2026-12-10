"""检索端口（02 文档 §5.4，定义方：组长 shared）。

默认提供本地实现，可离线跑通、可测；Milvus 实现作为可选增强，接口不变。
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class RetrievalPort(Protocol):
    """向量 / 关键词检索端口。"""

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """检索片段。

        返回 [{"text": ..., "score": ..., "metadata": {...}}]，
        metadata 含 chapterId / title / headingPath。
        """
        ...
