"""POST /api/v1/teaching/ask 路由集成测试（覆盖依赖，不调用真实 LLM/向量模型）。"""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from api import dependencies
from api.main import app
from api.routes import teaching
from shared.infrastructure.llm.fake import FakeLLMAdapter


class FakeRetrieval:
    """路由测试用检索替身。"""

    def search(self, query: str, top_k: int, collection: str, threshold: float | None = None) -> list[dict]:
        return [
            {
                "text": "goroutine 是 Go 的轻量级并发单元。",
                "score": 0.9,
                "metadata": {
                    "chapterId": "cha_1",
                    "title": "并发",
                    "headingPath": "第2章 > goroutine",
                },
            }
        ]


def test_teaching_ask_route_returns_contract_payload(db_session):
    def override_session():
        yield db_session

    app.dependency_overrides[dependencies.get_session] = override_session
    app.dependency_overrides[dependencies.get_llm] = lambda: FakeLLMAdapter(
        responses=[json.dumps({"answer": "goroutine 是轻量级并发单元。", "cited": [1]}, ensure_ascii=False)]
    )
    app.dependency_overrides[teaching.get_retrieval_dep] = lambda: FakeRetrieval()

    try:
        client = TestClient(app)
        response = client.post(
            "/api/v1/teaching/ask",
            json={
                "conversationId": "conv_api_001",
                "studentId": "stu_api_001",
                "message": "goroutine 是什么？",
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    body = response.json()
    assert body["code"] == 0
    assert body["data"]["answered"] is True
    assert body["data"]["answer"] == "goroutine 是轻量级并发单元。"
    assert body["data"]["sources"][0]["chapterId"] == "cha_1"
    assert body["data"]["sources"][0]["headingPath"] == "第2章 > goroutine"
