"""向量索引构建（Milvus 版）：切片向量写入向量库。

与 LocalIndexBuilder 的差别只有**向量存哪**：
- 本地版：向量落盘成 embeddings.npy，检索时在进程内做 numpy 点积；
- Milvus 版：向量写进 Milvus 集合，检索交给向量库做近邻搜索。

对外返回的字段口径完全一致（versionNo / indexDir / modelName / dim /
chunkCount / docCount / buildSeconds），应用层不需要知道自己用的是哪个底座。

版本隔离：每个版本一个物理集合（sales_kb_v3），与本地版「每个版本一个索引目录」
一一对应。版本切换即换集合，天然生效；回滚到历史版本仍然可用。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from contexts.admin_console.infrastructure.storage import kb_root, repo_root
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.kb_versions import milvus_collection_name
from shared.infrastructure.retrieval.milvus_client import (
    MilvusVectorStore,
    chunk_row,
    get_milvus_store,
)

logger = get_logger(__name__)


class MilvusIndexBuilder:
    """Milvus 向量索引构建器。"""

    def __init__(
        self,
        index_root: str | Path | None = None,
        store: MilvusVectorStore | None = None,
        uri: str | None = None,
        token: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self._root = Path(index_root) if index_root else kb_root()
        self._store = store
        self._uri = uri
        self._token = token
        self._timeout = float(timeout)

    @property
    def root(self) -> Path:
        return self._root

    def _get_store(self) -> MilvusVectorStore:
        if self._store is None:
            if not self._uri:
                raise RuntimeError("未配置 Milvus 地址（milvus_uri）")
            self._store = get_milvus_store(self._uri, self._token, self._timeout)
        return self._store

    def build(
        self,
        *,
        kb_type: str,
        version_no: int,
        chunks: list[dict[str, Any]],
        embedder: Any,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        collection = milvus_collection_name(kb_type, version_no)
        dim = int(embedder.dim)

        texts = [str(item.get("text") or "") for item in chunks]
        vectors = embedder.encode(texts) if texts else []

        store = self._get_store()
        # 同名集合可能留着上一次失败建库的半截数据：先重建再写。
        store.recreate_collection(collection, dim)
        rows = [
            chunk_row(chunk, vector)
            for chunk, vector in zip(chunks, vectors, strict=False)
        ]
        written = store.upsert(collection, rows)
        store.load_collection(collection)

        elapsed = round(time.perf_counter() - started, 3)
        doc_count = len({str(item.get("documentId")) for item in chunks})

        # 本地只留一份 manifest 作审计（检索不依赖它：向量与切片的真身在 Milvus）。
        index_dir = self._root / kb_type / "index" / str(version_no)
        index_dir.mkdir(parents=True, exist_ok=True)
        manifest = {
            "kbType": kb_type,
            "collection": collection,
            "vectorStore": "milvus",
            "versionNo": version_no,
            "model": embedder.model_name,
            "dim": dim,
            "chunkCount": written,
            "docCount": doc_count,
            "buildSeconds": elapsed,
        }
        (index_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info(
            "event=kb_index_built",
            kb_type=kb_type,
            version_no=version_no,
            collection=collection,
            chunk_count=written,
            build_seconds=elapsed,
        )
        return {
            "versionNo": version_no,
            "indexDir": self._relative(index_dir),
            "modelName": embedder.model_name,
            "dim": dim,
            "chunkCount": written,
            "docCount": doc_count,
            "buildSeconds": elapsed,
        }

    @staticmethod
    def _relative(path: Path) -> str:
        try:
            return path.resolve().relative_to(repo_root()).as_posix()
        except ValueError:
            return path.as_posix()
