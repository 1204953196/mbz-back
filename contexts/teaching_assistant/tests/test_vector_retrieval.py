"""本地向量检索测试（注入 fake embedder，不加载真实模型）。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from contexts.teaching_assistant.infrastructure.vector_retrieval import (
    UnavailableRetrieval,
    VectorRetrievalImpl,
    get_vector_retrieval,
)


def _write_index(index_dir: Path) -> None:
    chunks = [
        {
            "text": "alpha chunk",
            "metadata": {"chapterId": "cha_alpha", "title": "alpha", "headingPath": "第1页"},
            "row": 0,
        },
        {
            "text": "beta chunk",
            "metadata": {"chapterId": "cha_beta", "title": "beta", "headingPath": "第2页"},
            "row": 1,
        },
    ]
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "manifest.json").write_text(
        json.dumps({"model": "fake", "dim": 2, "count": 2}),
        encoding="utf-8",
    )
    with (index_dir / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False))
            handle.write("\n")
    np.save(index_dir / "embeddings.npy", np.array([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32))


def _fake_embedder(texts: list[str]) -> np.ndarray:
    mapping = {"alpha": [1.0, 0.0], "beta": [0.0, 1.0]}
    return np.array([mapping.get(text, [0.0, 0.0]) for text in texts], dtype=np.float32)


def test_search_returns_most_similar_chunk(tmp_path: Path):
    _write_index(tmp_path)
    retrieval = VectorRetrievalImpl(tmp_path, embedder=_fake_embedder)
    results = retrieval.search("alpha", top_k=2, collection="teaching_assistant_pdfs")
    assert len(results) == 1
    assert results[0]["text"] == "alpha chunk"
    assert results[0]["score"] == 1.0
    assert results[0]["metadata"]["chapterId"] == "cha_alpha"


def test_threshold_filters_results(tmp_path: Path):
    _write_index(tmp_path)
    retrieval = VectorRetrievalImpl(tmp_path, embedder=_fake_embedder)
    assert retrieval.search("alpha", top_k=2, collection="x", threshold=0.9)
    assert retrieval.search("alpha", top_k=2, collection="x", threshold=1.1) == []


def test_zero_top_k_and_unknown_query_return_empty(tmp_path: Path):
    _write_index(tmp_path)
    retrieval = VectorRetrievalImpl(tmp_path, embedder=_fake_embedder)
    assert retrieval.search("alpha", top_k=0, collection="x") == []
    assert retrieval.search("unknown", top_k=2, collection="x") == []


def test_missing_manifest_returns_explicit_empty_retrieval(tmp_path: Path):
    """索引缺失时必须显式不可用，不能改用别的课程语料。"""
    get_vector_retrieval.cache_clear()
    try:
        retrieval = get_vector_retrieval(str(tmp_path))
    finally:
        get_vector_retrieval.cache_clear()
    assert isinstance(retrieval, UnavailableRetrieval)
    assert retrieval.reason == "manifest_missing"
    assert retrieval.search("什么是知识图谱？", top_k=5, collection="teaching_assistant_pdfs") == []


def test_model_load_failure_returns_explicit_empty_retrieval(tmp_path: Path, monkeypatch):
    """manifest 在但模型加载失败：同样显式不可用，且保留可读原因。"""
    _write_index(tmp_path)

    def _raise(_name: str):
        raise RuntimeError("model not cached")

    monkeypatch.setattr(
        "contexts.teaching_assistant.infrastructure.vector_retrieval._load_sentence_transformer",
        _raise,
    )
    get_vector_retrieval.cache_clear()
    try:
        retrieval = get_vector_retrieval(str(tmp_path))
    finally:
        get_vector_retrieval.cache_clear()
    assert isinstance(retrieval, UnavailableRetrieval)
    assert retrieval.reason == "index_unavailable"
    assert retrieval.search("alpha", top_k=3, collection="x") == []
