"""知识库检索底座：按「集合 + active 版本」加载（D-19）。

集合固定两个，各自独立索引目录，互不串库：
- sales_kb    营销助手资料库
- teaching_kb 智能助教资料库

每库任一时刻只有一个 active 版本（kb_index_versions.is_active=1，由应用层在
切换版本的事务里保证唯一）。版本切换后进程内缓存**自动失效重载**，
助手下一次检索就用上新索引，不需要重启服务。

索引不可用（目录缺失 / manifest 损坏 / 维度不符 / 模型加载失败）时，
一律**显式空检索 + ERROR 日志**，绝不退回别的语料静默降级。
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models.kb import KbIndexVersion
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.embedder import EmbedderPort, EmbeddingUnavailableError, get_embedder
from shared.infrastructure.retrieval.kb_versions import (
    COLLECTION_BY_KB_TYPE,
    KB_TYPE_BY_COLLECTION,
    active_version_payload,
    resolve_active_version,
    resolve_version,
)

logger = get_logger(__name__)

__all__ = [
    "COLLECTION_BY_KB_TYPE",
    "KB_TYPE_BY_COLLECTION",
    "KbIndexStore",
    "LoadedIndex",
    "UnavailableKbRetrieval",
]


def _repo_root() -> Path:
    """仓库根目录（shared/infrastructure/retrieval/... 往上三层）。"""
    return Path(__file__).resolve().parents[3]


@dataclass(frozen=True)
class LoadedIndex:
    """已加载到内存的索引。"""

    version_id: str
    version_no: int
    index_dir: Path
    model_name: str
    dim: int
    chunks: list[dict[str, Any]]
    embeddings: Any


class UnavailableKbRetrieval:
    """索引不可用时的显式空检索（不静默降级）。"""

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        return []


class KbIndexStore:
    """按集合 + active 版本加载并检索知识库索引。"""

    def __init__(
        self,
        *,
        session_factory: Any,
        embedder: EmbedderPort | None = None,
        index_root: str | Path | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._embedder = embedder
        self._index_root = Path(index_root or get_settings().kb_index_root)
        self._lock = threading.Lock()
        self._cache: dict[str, LoadedIndex] = {}

    # ------------------------------------------------------------------
    # 版本解析
    # ------------------------------------------------------------------
    def _resolve_active_version(self, kb_type: str) -> KbIndexVersion | None:
        """查该库当前生效的版本（每库唯一）。

        口径与 Milvus 实现共用 shared/infrastructure/retrieval/kb_versions.py，
        两个底座对「哪个版本生效」的理解必须完全一致。
        """
        return resolve_active_version(self._session_factory, kb_type)

    def active_version_no(self, kb_type: str) -> int | None:
        version = self._resolve_active_version(kb_type)
        return version.version_no if version is not None else None

    def active_index_status(self, kb_type: str) -> dict[str, Any]:
        """生效版本的索引是否真的可用（目录在不在、manifest 能不能读）。

        DB 里记着 active 版本、磁盘目录却没了的情况会让检索静默空检索；
        这里给出明确状态，供后台概览判断，避免页面显示「已就绪」而实际查不到。
        """
        version = self._resolve_active_version(kb_type)
        if version is None:
            return {
                "available": False,
                "reason": "no_active_version",
                "versionNo": None,
                "chunkCount": 0,
            }
        index_dir = Path(version.index_dir)
        if not index_dir.is_absolute():
            index_dir = _repo_root() / index_dir
        manifest_path = index_dir / "manifest.json"
        if not manifest_path.is_file():
            return {
                "available": False,
                "reason": "index_missing",
                "versionNo": version.version_no,
                "chunkCount": 0,
            }
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {
                "available": False,
                "reason": "index_unreadable",
                "versionNo": version.version_no,
                "chunkCount": 0,
            }
        return {
            "available": True,
            "reason": None,
            "versionNo": version.version_no,
            "chunkCount": int(manifest.get("chunkCount") or 0),
        }

    def version_index_status(self, kb_type: str, version_no: int) -> dict[str, Any]:
        """指定版本的索引是否还在磁盘上（回滚前校验用）。

        DB 里记着某个版本，不代表这个版本的索引目录还在：
        容器重建、目录被清掉都会让历史版本「有记录、无数据」。
        """
        version = resolve_version(self._session_factory, kb_type, version_no)
        if version is None:
            return {
                "available": False,
                "reason": "version_not_found",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        index_dir = Path(version.index_dir)
        if not index_dir.is_absolute():
            index_dir = _repo_root() / index_dir
        manifest_path = index_dir / "manifest.json"
        if not manifest_path.is_file():
            return {
                "available": False,
                "reason": "index_missing",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {
                "available": False,
                "reason": "index_unreadable",
                "versionNo": int(version_no),
                "chunkCount": 0,
            }
        chunk_count = int(manifest.get("chunkCount") or 0)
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

    def probe_index(self, kb_type: str) -> dict[str, Any]:
        """探测生效索引能否真正取用（真实加载一次，顺带预热模型）。"""
        index = self.load_index(kb_type)
        if index is None:
            return {
                "available": False,
                "reason": "index_unavailable",
                "activeVersionNo": None,
                "chunkCount": 0,
            }
        return {
            "available": True,
            "reason": None,
            "activeVersionNo": index.version_no,
            "chunkCount": len(index.chunks),
        }

    def active_version(self, kb_type: str) -> dict[str, Any] | None:
        """当前生效版本的元信息（后台版本列表用）。"""
        version = self._resolve_active_version(kb_type)
        if version is None:
            return None
        return active_version_payload(version)

    # ------------------------------------------------------------------
    # 索引加载
    # ------------------------------------------------------------------
    def load_index(self, kb_type: str) -> LoadedIndex | None:
        """加载 active 索引；版本变化则重新加载。"""
        version = self._resolve_active_version(kb_type)
        if version is None:
            logger.error("event=kb_index_no_active_version", kb_type=kb_type)
            return None

        with self._lock:
            cached = self._cache.get(kb_type)
            if cached is not None and cached.version_id == version.id:
                return cached

        index = self._load_from_disk(version)
        if index is None:
            return None
        with self._lock:
            self._cache[kb_type] = index
        logger.info(
            "event=kb_index_loaded",
            kb_type=kb_type,
            version_no=index.version_no,
            chunk_count=len(index.chunks),
            dim=index.dim,
        )
        return index

    def _load_from_disk(self, version: KbIndexVersion) -> LoadedIndex | None:
        index_dir = Path(version.index_dir)
        if not index_dir.is_absolute():
            index_dir = _repo_root() / index_dir
        manifest_path = index_dir / "manifest.json"
        if not manifest_path.exists():
            logger.error(
                "event=kb_index_missing",
                kb_type=version.kb_type,
                index_dir=str(index_dir),
            )
            return None
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            chunks = self._load_chunks(index_dir)
            import numpy as np

            embeddings = np.load(index_dir / "embeddings.npy").astype(np.float32)
        except Exception as exc:  # noqa: BLE001 - 索引损坏要显式失败
            logger.error(
                "event=kb_index_unreadable",
                kb_type=version.kb_type,
                index_dir=str(index_dir),
                error_type=type(exc).__name__,
            )
            return None
        if embeddings.ndim != 2 or embeddings.shape[0] != len(chunks):
            logger.error(
                "event=kb_index_inconsistent",
                kb_type=version.kb_type,
                index_dir=str(index_dir),
                vectors=int(embeddings.shape[0]) if embeddings.ndim == 2 else -1,
                chunks=len(chunks),
            )
            return None
        model_name = str(manifest.get("model") or version.model_name)
        dim = int(manifest.get("dim") or embeddings.shape[1])
        if embeddings.shape[1] != dim:
            logger.error(
                "event=kb_index_dim_mismatch",
                kb_type=version.kb_type,
                index_dir=str(index_dir),
                manifest_dim=dim,
                vector_dim=int(embeddings.shape[1]),
            )
            return None
        return LoadedIndex(
            version_id=version.id,
            version_no=int(version.version_no),
            index_dir=index_dir,
            model_name=model_name,
            dim=dim,
            chunks=chunks,
            embeddings=embeddings,
        )

    @staticmethod
    def _load_chunks(index_dir: Path) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        path = index_dir / "chunks.jsonl"
        if not path.exists():
            return chunks
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict) and item.get("text"):
                chunks.append(item)
        return chunks

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------
    def _encode(self, query: str, index: LoadedIndex) -> Any:
        embedder = self._embedder
        if embedder is None:
            try:
                embedder = get_embedder(index.model_name)
            except EmbeddingUnavailableError as exc:
                logger.error(
                    "event=kb_embedder_unavailable",
                    kb_type=index.version_id,
                    model=index.model_name,
                    error=str(exc)[:200],
                )
                return None
        if embedder.dim != index.dim:
            logger.error(
                "event=kb_embedder_dim_mismatch",
                model=index.model_name,
                embedder_dim=embedder.dim,
                index_dim=index.dim,
            )
            return None
        try:
            vectors = embedder.encode([query])
        except Exception as exc:  # noqa: BLE001 - 编码失败要显式降级
            logger.error(
                "event=kb_encode_failed",
                model=index.model_name,
                error_type=type(exc).__name__,
            )
            return None
        if not vectors:
            return None
        import numpy as np

        return np.asarray(vectors[0], dtype=np.float32)

    def search_raw(self, query: str, top_k: int, collection: str) -> list[dict[str, Any]]:
        """检索并返回带分数的片段，**不做阈值过滤**（后台检索测试用）。"""
        kb_type = KB_TYPE_BY_COLLECTION.get(collection)
        if kb_type is None:
            logger.error("event=kb_collection_unknown", collection=collection)
            return []
        if top_k <= 0 or not query.strip():
            return []
        index = self.load_index(kb_type)
        if index is None or not index.chunks:
            return []
        vector = self._encode(query, index)
        if vector is None:
            return []
        import numpy as np

        scores = index.embeddings @ vector
        order = np.argsort(-scores)[:top_k]
        results: list[dict[str, Any]] = []
        for position in order:
            score = float(scores[int(position)])
            chunk = index.chunks[int(position)]
            metadata = chunk.get("metadata") if isinstance(chunk.get("metadata"), dict) else {}
            results.append(
                {
                    "text": str(chunk.get("text") or ""),
                    "score": round(score, 4),
                    "metadata": metadata or {},
                    "chunkId": chunk.get("chunkId"),
                    "documentId": chunk.get("documentId"),
                    "title": chunk.get("title"),
                    "headingPath": chunk.get("headingPath"),
                    "pageNo": chunk.get("pageNo"),
                }
            )
        return results

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict[str, Any]]:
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
