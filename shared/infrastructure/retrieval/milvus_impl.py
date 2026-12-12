"""Milvus 版知识库检索底座（D-19：集合 + active 版本）。

与本地 .npy 实现（KbIndexStore）**对外接口完全一致**，
上层（后台资料库、营销助手、答疑路由）只认 KbRetrievalPort 协议，
不关心底层是本地文件还是 Milvus（D-12：接口不变，Milvus 只是可选增强）。

版本模型：每个索引版本一个物理集合（sales_kb_v3 / teaching_kb_v1），
与本地实现的「每个版本一个索引目录」一一对应。
- 版本切换 = 换集合，天然生效，不需要清理旧数据；
- 回滚到历史版本仍然可用（旧集合还在）；
- 检索语句不需要按版本过滤，保持简单。

红线（D-19）：索引不可用时**显式空检索 + ERROR 日志**，
绝不静默降级到别的语料或本地文件。
"""

from __future__ import annotations

import threading
from typing import Any

from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.embedder import (
    EmbedderPort,
    EmbeddingUnavailableError,
    get_embedder,
)
from shared.infrastructure.retrieval.kb_versions import (
    KB_TYPE_BY_COLLECTION,
    active_version_payload,
    milvus_collection_name,
    resolve_active_version,
)
from shared.infrastructure.retrieval.milvus_client import (
    MilvusUnavailableError,
    MilvusVectorStore,
    get_milvus_store,
)

logger = get_logger(__name__)

#: 检索时取回的字段（metadata 由它们拼出来）
OUTPUT_FIELDS = [
    "chunk_id",
    "text",
    "title",
    "heading_path",
    "document_id",
    "chapter_id",
    "page_no",
    "seq",
    "kb_type",
]


class MilvusRetrievalImpl:
    """按「集合 + active 版本」从 Milvus 检索。"""

    def __init__(
        self,
        *,
        session_factory: Any,
        embedder: EmbedderPort | None = None,
        store: MilvusVectorStore | None = None,
        uri: str | None = None,
        token: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._session_factory = session_factory
        self._embedder = embedder
        self._uri = uri
        self._token = token
        self._timeout = float(timeout)
        self._store = store
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # 版本解析
    # ------------------------------------------------------------------
    def _active_version(self, kb_type: str) -> Any:
        return resolve_active_version(self._session_factory, kb_type)

    def active_version_no(self, kb_type: str) -> int | None:
        version = self._active_version(kb_type)
        return int(version.version_no) if version is not None else None

    def active_version(self, kb_type: str) -> dict[str, Any] | None:
        version = self._active_version(kb_type)
        if version is None:
            return None
        return active_version_payload(version)

    def probe_index(self, kb_type: str) -> dict[str, Any]:
        """探测生效索引能否真正取用（集合在不在、里面有没有数据）。"""
        status = self.active_index_status(kb_type)
        return {
            "available": bool(status.get("available")),
            "reason": status.get("reason"),
            "activeVersionNo": status.get("versionNo"),
            "chunkCount": int(status.get("chunkCount") or 0),
        }

    def active_index_status(self, kb_type: str) -> dict[str, Any]:
        """生效索引是否真的可用（集合在不在、里面有没有数据）。"""
        version = self._active_version(kb_type)
        if version is None:
            return {
                "available": False,
                "reason": "no_active_version",
                "versionNo": None,
                "chunkCount": 0,
            }
        collection = milvus_collection_name(kb_type, int(version.version_no))
        try:
            store = self._get_store()
            if not store.collection_exists(collection):
                return {
                    "available": False,
                    "reason": "index_missing",
                    "versionNo": int(version.version_no),
                    "chunkCount": 0,
                }
            chunk_count = store.row_count(collection)
        except Exception as exc:  # noqa: BLE001 - 不可用要显式失败
            logger.error(
                "event=kb_milvus_status_failed",
                kb_type=kb_type,
                collection=collection,
                error_type=type(exc).__name__,
            )
            return {
                "available": False,
                "reason": "milvus_unavailable",
                "versionNo": int(version.version_no),
                "chunkCount": 0,
            }
        return {
            "available": True,
            "reason": None,
            "versionNo": int(version.version_no),
            "chunkCount": chunk_count,
        }

    def version_index_status(self, kb_type: str, version_no: int) -> dict[str, Any]:
        """指定版本的集合是否还在、里面有没有数据（回滚前校验用）。

        每个版本一个物理集合：老版本可能是本地 .npy 建的，
        在向量库里从来没有对应集合；集合里没数据也一样切过去查不到。
        """
        collection = milvus_collection_name(kb_type, int(version_no))
        try:
            store = self._get_store()
            if not store.collection_exists(collection):
                return {
                    "available": False,
                    "reason": "index_missing",
                    "versionNo": int(version_no),
                    "chunkCount": 0,
                }
            chunk_count = store.row_count(collection)
        except Exception as exc:  # noqa: BLE001 - 不可用要显式失败
            logger.error(
                "event=kb_milvus_status_failed",
                kb_type=kb_type,
                collection=collection,
                error_type=type(exc).__name__,
            )
            return {
                "available": False,
                "reason": "milvus_unavailable",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        if chunk_count <= 0:
            return {
                "available": False,
                "reason": "index_empty",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        return {
            "available": True,
            "reason": None,
            "versionNo": int(version_no),
            "chunkCount": chunk_count,
        }

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------
    def _get_store(self) -> MilvusVectorStore:
        if self._store is None:
            with self._lock:
                if self._store is None:
                    if not self._uri:
                        raise MilvusUnavailableError("未配置 Milvus 地址（milvus_uri）")
                    self._store = get_milvus_store(
                        self._uri, self._token, self._timeout
                    )
        return self._store

    def _encode(self, query: str, model_name: str, dim: int) -> list[float] | None:
        """把查询编码成向量；失败记 ERROR 并返回 None（显式空检索）。"""
        embedder = self._embedder
        if embedder is None:
            try:
                embedder = get_embedder(model_name)
            except EmbeddingUnavailableError as exc:
                logger.error(
                    "event=kb_embedder_unavailable",
                    model=model_name,
                    error=str(exc)[:200],
                )
                return None
        if int(embedder.dim) != int(dim):
            logger.error(
                "event=kb_embedder_dim_mismatch",
                model=model_name,
                embedder_dim=int(embedder.dim),
                index_dim=int(dim),
            )
            return None
        try:
            vectors = embedder.encode([query])
        except Exception as exc:  # noqa: BLE001 - 编码失败要显式降级
            logger.error(
                "event=kb_encode_failed",
                model=model_name,
                error_type=type(exc).__name__,
            )
            return None
        if not vectors:
            return None
        return [float(value) for value in vectors[0]]

    def search_raw(self, query: str, top_k: int, collection: str) -> list[dict[str, Any]]:
        """检索并返回带分数的片段，**不做阈值过滤**（后台检索测试用）。"""
        kb_type = KB_TYPE_BY_COLLECTION.get(collection)
        if kb_type is None:
            logger.error("event=kb_collection_unknown", collection=collection)
            return []
        if top_k <= 0 or not query.strip():
            return []
        version = self._active_version(kb_type)
        if version is None:
            logger.error("event=kb_index_no_active_version", kb_type=kb_type)
            return []
        physical = milvus_collection_name(kb_type, int(version.version_no))
        vector = self._encode(query, str(version.model_name), int(version.dim))
        if vector is None:
            return []
        try:
            hits = self._get_store().search(physical, vector, top_k, OUTPUT_FIELDS)
        except Exception as exc:  # noqa: BLE001 - 索引不可用要显式空检索
            logger.error(
                "event=kb_milvus_search_failed",
                kb_type=kb_type,
                collection=physical,
                error_type=type(exc).__name__,
            )
            return []
        results: list[dict[str, Any]] = []
        for hit in hits:
            entity = hit.get("entity") or {}
            metadata = {
                "chunkId": str(entity.get("chunk_id") or ""),
                "documentId": str(entity.get("document_id") or ""),
                "kbType": str(entity.get("kb_type") or ""),
                "title": str(entity.get("title") or ""),
                "headingPath": str(entity.get("heading_path") or ""),
                "pageNo": int(entity.get("page_no") or 0) or None,
                "chapterId": str(entity.get("chapter_id") or ""),
                "seq": int(entity.get("seq") or 0),
            }
            results.append(
                {
                    "text": str(entity.get("text") or ""),
                    "score": round(float(hit.get("distance") or 0.0), 4),
                    "metadata": metadata,
                    "chunkId": metadata["chunkId"],
                    "documentId": metadata["documentId"],
                    "title": metadata["title"],
                    "headingPath": metadata["headingPath"],
                    "pageNo": metadata["pageNo"],
                }
            )
        return results

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """RetrievalPort 实现：按 active 版本检索并按阈值过滤。"""
        hits = self.search_raw(query, top_k, collection)
        if threshold is None:
            return [
                {"text": hit["text"], "score": hit["score"], "metadata": hit["metadata"]}
                for hit in hits
            ]
        return [
            {"text": hit["text"], "score": hit["score"], "metadata": hit["metadata"]}
            for hit in hits
            if hit["score"] >= threshold
        ]
