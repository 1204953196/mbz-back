"""LocalRetrievalImpl：本地离线检索（不装 Milvus 也能跑通，D-12）。

数据来源优先级：
1. chunks_file（JSONL：每行一个 {"text", "metadata"}）
2. 兜底：扫描 data/docs/*.md，按二级标题切块

打分：查询词与切块的词项重合度（Jaccard 风格），结果确定、可离线复现。
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from shared.infrastructure.config import get_settings

_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9_]+")


def tokenize(text: str) -> list[str]:
    """切词：中文按字、英文数字按词。"""
    if not text:
        return []
    return [token.lower() for token in _TOKEN_RE.findall(text)]


def stable_id(prefix: str, *parts: str) -> str:
    """确定性 ID：{prefix}_{12 位十六进制}，符合 D-08 的 ID 形状（可复现，不用随机数）。"""
    digest = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def _score(query_tokens: set[str], doc_tokens: set[str]) -> float:
    """重合度打分（0~1）。"""
    if not query_tokens or not doc_tokens:
        return 0.0
    overlap = query_tokens & doc_tokens
    if not overlap:
        return 0.0
    return len(overlap) / len(query_tokens | doc_tokens)


class LocalRetrievalImpl:
    """本地关键词检索实现。"""

    def __init__(self, chunks_file: str | None = None, docs_dir: str | None = None) -> None:
        settings = get_settings()
        self._chunks_file = Path(chunks_file or settings.chunks_file)
        self._docs_dir = Path(docs_dir or "data/docs")
        self._cache: list[dict[str, Any]] | None = None

    # --- 数据加载 ---
    def _load_chunks(self) -> list[dict[str, Any]]:
        if self._cache is not None:
            return self._cache
        chunks: list[dict[str, Any]] = []
        if self._chunks_file.exists():
            for line in self._chunks_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if isinstance(item, dict) and item.get("text"):
                    chunks.append(item)
        if not chunks:
            chunks = self._load_from_docs()
        self._cache = chunks
        return chunks

    def _load_from_docs(self) -> list[dict[str, Any]]:
        """兜底：扫描 data/docs/*.md，按 ## 标题切块。"""
        chunks: list[dict[str, Any]] = []
        if not self._docs_dir.exists():
            return chunks
        for path in sorted(self._docs_dir.glob("*.md")):
            content = path.read_text(encoding="utf-8")
            document_title = path.stem
            sections = re.split(r"(?m)^##\s+", content)
            for index, section in enumerate(sections):
                section = section.strip()
                if not section:
                    continue
                heading, _, _body = section.partition("\n")
                chunks.append(
                    {
                        "text": section,
                        "metadata": {
                            "chapterId": stable_id("cha", path.stem, str(index)),
                            "title": document_title,
                            "headingPath": heading.strip() or document_title,
                            "sourcePath": str(path).replace("\\", "/"),
                        },
                    }
                )
        return chunks

    # --- RetrievalPort 实现 ---
    def search(
        self,
        query: str,
        top_k: int,
        collection: str,
        threshold: float | None = None,
    ) -> list[dict]:
        """检索最相关的 top_k 个片段。"""
        query_tokens = set(tokenize(query))
        if not query_tokens:
            return []
        scored: list[dict[str, Any]] = []
        for chunk in self._load_chunks():
            text = str(chunk.get("text") or "")
            metadata = chunk.get("metadata") or {}
            doc_tokens = set(
                tokenize(f"{text} {metadata.get('title', '')} {metadata.get('headingPath', '')}")
            )
            score = _score(query_tokens, doc_tokens)
            if score <= 0:
                continue
            scored.append({"text": text, "score": round(score, 4), "metadata": metadata})
        scored.sort(key=lambda item: (-item["score"], str(item["metadata"].get("chapterId", ""))))
        results = scored[: max(0, top_k)]
        if threshold is not None:
            results = [item for item in results if item["score"] >= threshold]
        return results
