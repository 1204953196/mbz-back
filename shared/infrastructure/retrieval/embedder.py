"""Embedding 端口与本地实现（D-12：本期不部署真实 Milvus/BGE-M3）。

全项目**唯一**允许加载 sentence-transformers 的地方；context 层只依赖 EmbedderPort，
不许直接 import 任何模型 SDK。

模型权重必须已在本地缓存（local_files_only=True），需要联网下载时由配置
kb_embedding_allow_download 显式打开 —— 默认关闭，保证生产可离线、可复现。
模型不可用时抛 EmbeddingUnavailableError，调用方据此显式失败或空检索，
**不允许**悄悄换成别的向量表示。
"""

from __future__ import annotations

import threading
from functools import lru_cache
from typing import Protocol, runtime_checkable

from shared.infrastructure.config import get_settings
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class EmbeddingUnavailableError(RuntimeError):
    """embedding 模型不可用（未安装 / 未下载 / 加载失败）。"""


@runtime_checkable
class EmbedderPort(Protocol):
    """把文本编码成归一化向量的端口。"""

    @property
    def model_name(self) -> str:
        """建库时写进 manifest 的模型名。"""
        ...

    @property
    def dim(self) -> int:
        """向量维度。"""
        ...

    def encode(self, texts: list[str]) -> list[list[float]]:
        """批量编码；返回与输入等长的向量列表。"""
        ...


class SentenceTransformerEmbedder:
    """本地 sentence-transformers 实现（CPU、归一化向量）。"""

    def __init__(self, model_name: str, *, allow_download: bool = False) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - 依赖缺失时的显式失败
            raise EmbeddingUnavailableError(
                "未安装 sentence-transformers，无法向量化"
            ) from exc
        try:
            self._model = SentenceTransformer(
                model_name, device="cpu", local_files_only=not allow_download
            )
        except Exception as exc:  # noqa: BLE001 - 加载失败要给出可读原因
            raise EmbeddingUnavailableError(
                f"embedding 模型不可用：{model_name}（本地缓存缺失或加载失败）"
            ) from exc
        self._model_name = model_name
        self._dim = int(self._model.get_sentence_embedding_dimension())
        self._lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dim(self) -> int:
        return self._dim

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        with self._lock:
            vectors = self._model.encode(
                list(texts),
                batch_size=32,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
        return [[float(value) for value in row] for row in vectors]


@lru_cache(maxsize=4)
def _load_embedder(model_name: str, allow_download: bool) -> EmbedderPort:
    """真正加载模型（按「模型名 + 是否允许下载」缓存）。"""
    logger.info("event=embedder_load", model=model_name, allow_download=allow_download)
    return SentenceTransformerEmbedder(model_name, allow_download=allow_download)


def get_embedder(model_name: str | None = None, allow_download: bool | None = None) -> EmbedderPort:
    """进程内单例；同一个模型只加载一次。

    模型名先归一化再进缓存：否则 get_embedder() 与 get_embedder("默认模型名")
    是两个不同的缓存键，同一个模型会被加载两遍（内存翻倍、首次建库慢一倍）。
    """
    settings = get_settings()
    name = model_name or settings.kb_embedding_model
    download = settings.kb_embedding_allow_download if allow_download is None else allow_download
    return _load_embedder(name, bool(download))
