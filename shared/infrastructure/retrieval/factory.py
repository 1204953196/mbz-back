"""检索底座工厂：按配置选本地实现还是 Milvus 实现。

D-12：向量检索统一走 RetrievalPort，默认提供本地实现（可离线跑通、可测），
Milvus 实现作为可选增强，**接口不变**。

配置项（环境变量同名）：
- KB_VECTOR_STORE=local|milvus —— 默认 local；
- MILVUS_URI —— Milvus 地址，例如 http://milvus:19530；
- MILVUS_TOKEN —— 可选，完整版 Milvus 的鉴权口令；
- MILVUS_TIMEOUT —— 可选，连接/调用超时秒数。

调用方只管拿对象，不自己判断用哪个底座。
"""

from __future__ import annotations

from typing import Any

from shared.infrastructure.config import get_settings
from shared.infrastructure.retrieval.embedder import EmbedderPort
from shared.infrastructure.retrieval.kb_index import KbIndexStore
from shared.infrastructure.retrieval.kb_port import KbRetrievalPort
from shared.infrastructure.retrieval.milvus_impl import MilvusRetrievalImpl

#: 向量库底座取值
VECTOR_STORE_LOCAL = "local"
VECTOR_STORE_MILVUS = "milvus"


def build_kb_retrieval(
    *,
    session_factory: Any,
    embedder: EmbedderPort | None = None,
    index_root: str | None = None,
) -> KbRetrievalPort:
    """按配置构造检索底座（默认本地 .npy，配成 milvus 时走 Milvus）。"""
    settings = get_settings()
    if str(settings.kb_vector_store).strip().lower() == VECTOR_STORE_MILVUS:
        return MilvusRetrievalImpl(
            session_factory=session_factory,
            embedder=embedder,
            uri=settings.milvus_uri or None,
            token=settings.milvus_token or None,
            timeout=float(settings.milvus_timeout),
        )
    return KbIndexStore(
        session_factory=session_factory,
        embedder=embedder,
        index_root=index_root or settings.kb_index_root,
    )
