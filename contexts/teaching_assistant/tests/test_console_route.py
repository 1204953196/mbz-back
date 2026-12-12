"""调试台路由测试（只挂本域 router，不 import api.main，避免破坏 contexts-independent）。"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.dependencies import get_llm, get_settings_dep
from api.routes.teaching import router
from contexts.teaching_assistant.infrastructure.vector_retrieval import UnavailableRetrieval
from shared.common.exception.base import NotFoundException
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.fake import FakeLLMAdapter

PREFIX = "/api/v1/teaching"


def _client(settings: Settings | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix=PREFIX)
    if settings is not None:
        app.dependency_overrides[get_settings_dep] = lambda: settings
    return TestClient(app)


def test_console_page_returns_html():
    response = _client().get(f"{PREFIX}/console")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "课件答疑" in response.text
    assert "/console/status" in response.text


def test_console_status_reports_provider_and_index():
    body = _client().get(f"{PREFIX}/console/status").json()
    assert body["code"] == 0
    data = body["data"]
    assert data["provider"] == "fake"
    assert data["threshold"] == 0.45
    assert data["topK"] == 5
    assert data["collection"] == "teaching_assistant_pdfs"
    assert data["index"]["manifestPresent"] is True
    assert data["index"]["chunkCount"] > 0
    assert "***" in data["databaseUrl"] or "mysql" in data["databaseUrl"]
    assert data["historyReady"] is True


def test_console_is_hidden_in_production():
    client = _client(Settings(app_env="prod"))
    with pytest.raises(NotFoundException):
        client.get(f"{PREFIX}/console")
    with pytest.raises(NotFoundException):
        client.get(f"{PREFIX}/console/status")


class _Factory:
    """替身：可调用 + 带 cache_clear，模拟 get_vector_retrieval。"""

    def __init__(self, result) -> None:
        self.result = result
        self.cleared = 0

    def __call__(self):
        return self.result

    def cache_clear(self) -> None:
        self.cleared += 1


class _Available:
    def search(self, query, top_k, collection, threshold=None):
        return []


def test_probe_reports_unavailable_index(monkeypatch):
    factory = _Factory(UnavailableRetrieval("index_unavailable"))
    monkeypatch.setattr("api.routes.teaching.get_vector_retrieval", factory)
    body = _client().post(f"{PREFIX}/console/probe").json()
    assert body["code"] == 0
    assert body["data"]["available"] is False
    assert body["data"]["reason"] == "index_unavailable"
    assert factory.cleared == 1


def test_probe_reports_available_index(monkeypatch):
    factory = _Factory(_Available())
    monkeypatch.setattr("api.routes.teaching.get_vector_retrieval", factory)
    body = _client().post(f"{PREFIX}/console/probe").json()
    assert body["code"] == 0
    assert body["data"]["available"] is True
    assert body["data"]["reason"] is None
    assert body["data"]["elapsedMs"] >= 0
    assert factory.cleared == 0


class _ScoredRetrieval:
    """固定返回一条 score=0.5 的片段，用来验证阈值覆盖是否生效。"""

    def search(self, query, top_k, collection, threshold=None):
        return [
            {
                "text": "课件片段",
                "score": 0.5,
                "metadata": {"chapterId": "cha_x", "title": "t", "headingPath": "h"},
            }
        ]


def test_console_ask_honours_threshold_override(monkeypatch):
    monkeypatch.setattr("api.routes.teaching.get_vector_retrieval", lambda: _ScoredRetrieval())
    app = FastAPI()
    app.include_router(router, prefix=PREFIX)
    app.dependency_overrides[get_llm] = lambda: FakeLLMAdapter(
        responses=[json.dumps({"answer": "答案", "cited": [1]}, ensure_ascii=False)] * 2
    )
    client = TestClient(app)
    payload = {
        "conversationId": "conv_console_thr",
        "studentId": "stu_console_thr",
        "message": "问题",
    }

    low_body = client.post(f"{PREFIX}/console/ask?threshold=0.4", json=payload).json()
    high_body = client.post(
        f"{PREFIX}/console/ask?threshold=0.6&fallbackThreshold=0.6", json=payload
    ).json()

    assert low_body["data"]["answered"] is True
    assert len(low_body["data"]["sources"]) == 1
    assert low_body["debug"]["reason"] == "ok"
    assert low_body["debug"]["threshold"] == 0.4
    assert high_body["data"]["answered"] is False
    assert high_body["data"]["sources"] == []
    assert high_body["debug"]["reason"] == "no_chunks"
