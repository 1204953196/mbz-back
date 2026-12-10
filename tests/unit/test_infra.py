"""记忆 / 检索 / 响应封装 / 工具注册表单测。"""

from __future__ import annotations

import json
from pathlib import Path

from shared.infrastructure.memory.in_memory import InMemoryStore
from shared.infrastructure.memory.port import MemoryPort
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl, tokenize
from shared.infrastructure.retrieval.port import RetrievalPort
from shared.infrastructure.tool_registry.registry import ToolRegistry
from shared.infrastructure.web.response import ApiResponse, fail, ok, page_result


# --- memory ---
def test_memory_set_get_delete():
    store = InMemoryStore()
    store.set("conv_1", {"intent": "course_intro"})
    assert store.get("conv_1") == {"intent": "course_intro"}
    store.delete("conv_1")
    assert store.get("conv_1") is None


def test_memory_ttl_expires():
    store = InMemoryStore()
    store.set("k", "v", ttl_seconds=-1)
    assert store.get("k") is None


def test_memory_implements_port():
    assert isinstance(InMemoryStore(), MemoryPort)


# --- retrieval ---
def test_tokenize_chinese_and_ascii():
    tokens = tokenize("Go 并发 channel")
    assert "go" in tokens
    assert "channel" in tokens
    assert "并" in tokens


def test_local_retrieval_uses_chunks_file(tmp_path: Path):
    chunks = tmp_path / "chunks.jsonl"
    chunks.write_text(
        json.dumps(
            {
                "text": "goroutine 是轻量级并发单元",
                "metadata": {"chapterId": "cha_1", "title": "并发", "headingPath": "第2章 > goroutine"},
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    impl = LocalRetrievalImpl(chunks_file=str(chunks))
    results = impl.search("goroutine 并发", top_k=3, collection="courseware")
    assert results
    assert results[0]["metadata"]["chapterId"] == "cha_1"
    assert 0 < results[0]["score"] <= 1


def test_local_retrieval_threshold_filters(tmp_path: Path):
    chunks = tmp_path / "chunks.jsonl"
    chunks.write_text(
        json.dumps(
            {
                "text": "goroutine 并发",
                "metadata": {"chapterId": "cha_1", "title": "t", "headingPath": "h"},
            }
        ),
        encoding="utf-8",
    )
    impl = LocalRetrievalImpl(chunks_file=str(chunks))
    assert impl.search("goroutine", top_k=3, collection="c", threshold=0.99) == []


def test_local_retrieval_empty_query(tmp_path: Path):
    impl = LocalRetrievalImpl(chunks_file=str(tmp_path / "none.jsonl"))
    assert impl.search("", top_k=3, collection="c") == []


def test_local_retrieval_falls_back_to_docs(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "demo.md").write_text("# 标题\n\n## 小节\n\n正文内容。\n", encoding="utf-8")
    impl = LocalRetrievalImpl(chunks_file=str(tmp_path / "none.jsonl"), docs_dir=str(docs))
    results = impl.search("正文内容", top_k=3, collection="c")
    assert results
    assert "metadata" in results[0]


def test_retrieval_impl_implements_port(tmp_path: Path):
    impl = LocalRetrievalImpl(chunks_file=str(tmp_path / "none.jsonl"))
    assert isinstance(impl, RetrievalPort)


# --- response ---
def test_ok_shape_is_frozen():
    """{code, message, data, traceId} 唯一响应形状。"""
    payload = ok({"a": 1}).to_payload()
    assert set(payload.keys()) == {"code", "message", "data", "traceId"}
    assert payload["code"] == 0
    assert payload["message"] == "ok"
    assert payload["data"] == {"a": 1}


def test_ok_without_data_uses_null():
    payload = ok().to_payload()
    assert payload["data"] is None


def test_fail_uses_business_code():
    payload = fail(40400, "资源不存在").to_payload()
    assert payload["code"] == 40400
    assert payload["message"] == "资源不存在"
    assert payload["data"] is None


def test_api_response_alias_is_camel_case():
    payload = ApiResponse(data=None).model_dump(by_alias=True)
    assert "traceId" in payload


def test_page_result_shape():
    payload = page_result([1, 2], total=128, page=1, page_size=20)
    assert payload == {"items": [1, 2], "total": 128, "page": 1, "pageSize": 20}


# --- tool registry ---
def test_tool_registry_isolated_by_context():
    registry = ToolRegistry()
    registry.register("sales", "query_course", lambda: "ok")
    assert registry.get("sales", "query_course") is not None
    assert registry.get("teaching", "query_course") is None
    assert registry.list_tools("sales") == ["query_course"]


def test_tool_registry_clear():
    registry = ToolRegistry()
    registry.register("sales", "t", lambda: None)
    registry.clear("sales")
    assert registry.list_tools("sales") == []
