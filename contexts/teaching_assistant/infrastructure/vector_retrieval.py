"""本地向量检索实现（RetrievalPort）。

读取 pdf_ingest.py 生成的 manifest.json / chunks.jsonl / embeddings.npy，
查询时用同一个 sentence-transformers 模型编码问题，再做 cosine 检索。
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from contexts.teaching_assistant.infrastructure.pdf_ingest import (
    DEFAULT_INDEX_DIR,
    DEFAULT_MODEL,
)
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.port import RetrievalPort

logger = get_logger(__name__)
Embedder = Callable[[list[str]], np.ndarray]


@lru_cache(maxsize=2)
def _load_sentence_transformer(model_name: str):
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(model_name, device="cpu", local_files_only=True)


class VectorRetrievalImpl:
    """基于本地 embedding + numpy 余弦相似度的检索实现。"""

    def __init__(
        self,
        index_dir: str | Path = DEFAULT_INDEX_DIR,
        embedder: Embedder | None = None,
        model_name: str | None = None,
    ) -> None:
        self._index_dir = Path(index_dir)
        self._manifest = json.loads(
            (self._index_dir / "manifest.json").read_text(encoding="utf-8")
        )
        self._chunks = self._load_chunks()
        self._embeddings = np.load(self._index_dir / "embeddings.npy").astype(np.float32)
        if self._embeddings.ndim != 2 or self._embeddings.shape[0] != len(self._chunks):
            raise RuntimeError(
                f"向量索引不一致：embeddings={self._embeddings.shape}, chunks={len(self._chunks)}"
            )

        self._model_name = model_name or str(self._manifest.get("model") or DEFAULT_MODEL)
        self._embedder = embedder
        self._model = None
        self._lock = threading.Lock()
        if self._embedder is None:
            expected_dim = int(self._manifest.get("dim") or self._embeddings.shape[1])
            if self._embeddings.shape[1] != expected_dim:
                raise RuntimeError(
                    f"向量维度不一致：index={self._embeddings.shape[1]}, manifest={expected_dim}"
                )
            self._model = _load_sentence_transformer(self._model_name)

    def _load_chunks(self) -> list[dict[str, Any]]:
        chunks: list[dict[str, Any]] = []
        for line in (self._index_dir / "chunks.jsonl").read_text(encoding="utf-8").splitlines():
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

    def _encode(self, texts: list[str]) -> np.ndarray:
        with self._lock:
            if self._embedder is not None:
                vectors = self._embedder(texts)
            else:
                vectors = self._model.encode(
                    texts,
                    batch_size=32,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                )
        vectors = np.asarray(vectors, dtype=np.float32)
        if vectors.ndim == 1:
            vectors = vectors.reshape(1, -1)
        return vectors

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """按余弦相似度返回 top_k 片段。"""
        if top_k <= 0 or not self._chunks:
            return []
        query_vector = self._encode([query])[0]
        scores = self._embeddings @ query_vector
        order = np.argsort(-scores)[:top_k]
        results: list[dict] = []
        for index in order:
            score = float(scores[int(index)])
            if score <= 0:
                continue
            if threshold is not None and score < threshold:
                continue
            chunk = self._chunks[int(index)]
            results.append(
                {
                    "text": chunk["text"],
                    "score": round(score, 4),
                    "metadata": chunk.get("metadata") or {},
                }
            )
        return results


class UnavailableRetrieval:
    """向量索引不可用时的显式空检索。

    刻意**不**退回通用关键词语料（如 `data/chunks.jsonl`）：那是别的课程内容，
    当成课件依据会答非所问。这里一律返回空，让用例走固定兜底话术并置 answered=false，
    同时由 `get_vector_retrieval` 打 ERROR 日志，避免线上悄悄降级。
    """

    def __init__(self, reason: str) -> None:
        self.reason = reason

    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """索引不可用时不返回任何片段。"""
        return []


@lru_cache(maxsize=1)
def get_vector_retrieval(index_dir: str | None = None) -> RetrievalPort:
    """获取进程内单例；索引缺失或模型加载失败时返回显式空检索（不换语料）。"""
    path = Path(index_dir) if index_dir else DEFAULT_INDEX_DIR
    if not (path / "manifest.json").exists():
        logger.error("event=vector_index_missing", index_dir=str(path))
        return UnavailableRetrieval("manifest_missing")
    try:
        return VectorRetrievalImpl(path)
    except Exception as exc:  # noqa: BLE001 - 加载失败要能给出可读原因并显式降级
        logger.error(
            "event=vector_index_unavailable",
            index_dir=str(path),
            error_type=type(exc).__name__,
            error=str(exc)[:200],
        )
        return UnavailableRetrieval("index_unavailable")


if __name__ == "__main__":  # pragma: no cover
    retrieval = VectorRetrievalImpl()
    for query in ["什么是知识图谱？", "MCP 是什么？"]:
        print(query, retrieval.search(query, top_k=3, collection="teaching_assistant_pdfs"))
