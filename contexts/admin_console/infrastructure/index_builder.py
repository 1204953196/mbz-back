"""向量索引构建：写 manifest.json + chunks.jsonl + embeddings.npy。

目录结构：{index_root}/{kbType}/index/{versionNo}/
先写新目录，构建成功后才由应用层切 active，失败不动线上版本。
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from contexts.admin_console.infrastructure.storage import kb_root, repo_root
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class LocalIndexBuilder:
    """本地向量索引构建器。"""

    def __init__(self, index_root: str | Path | None = None) -> None:
        self._root = Path(index_root) if index_root else kb_root()

    @property
    def root(self) -> Path:
        return self._root

    def build(
        self,
        *,
        kb_type: str,
        version_no: int,
        chunks: list[dict[str, Any]],
        embedder: Any,
    ) -> dict[str, Any]:
        started = time.perf_counter()
        index_dir = self._root / kb_type / "index" / str(version_no)
        index_dir.mkdir(parents=True, exist_ok=True)

        texts = [str(item.get("text") or "") for item in chunks]
        vectors = embedder.encode(texts) if texts else []
        import numpy as np

        if vectors:
            matrix = np.asarray(vectors, dtype=np.float32)
        else:
            matrix = np.zeros((0, int(embedder.dim)), dtype=np.float32)

        records: list[dict[str, Any]] = []
        for item in chunks:
            metadata = {
                "chunkId": item.get("chunkId"),
                "documentId": item.get("documentId"),
                "kbType": kb_type,
                "title": item.get("title"),
                "headingPath": item.get("headingPath"),
                "pageNo": item.get("pageNo"),
                "chapterId": item.get("chapterId"),
                "seq": item.get("seq"),
            }
            records.append({**item, "metadata": metadata})

        with (index_dir / "chunks.jsonl").open("w", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

        np.save(index_dir / "embeddings.npy", matrix)

        elapsed = round(time.perf_counter() - started, 3)
        manifest = {
            "kbType": kb_type,
            "collection": f"{kb_type}_kb",
            "versionNo": version_no,
            "model": embedder.model_name,
            "dim": int(embedder.dim),
            "chunkCount": len(records),
            "docCount": len({str(item.get("documentId")) for item in records}),
            "buildSeconds": elapsed,
        }
        (index_dir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        logger.info(
            "event=kb_index_built",
            kb_type=kb_type,
            version_no=version_no,
            chunk_count=len(records),
            build_seconds=elapsed,
        )
        return {
            "versionNo": version_no,
            "indexDir": self._relative(index_dir),
            "modelName": embedder.model_name,
            "dim": int(embedder.dim),
            "chunkCount": len(records),
            "docCount": manifest["docCount"],
            "buildSeconds": elapsed,
        }

    @staticmethod
    def _relative(path: Path) -> str:
        try:
            return path.resolve().relative_to(repo_root()).as_posix()
        except ValueError:
            return path.as_posix()
