"""API 骨架集成测试：健康检查、响应包裹、异常路径。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from api.main import app

client = TestClient(app)


def test_health_returns_ok_shape():
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    assert payload["message"] == "ok"
    assert payload["data"]["status"] == "ok"
    assert "traceId" in payload


def test_health_sets_trace_id_header():
    response = client.get("/api/v1/health")
    assert response.headers.get("X-Trace-Id")


def test_root_route():
    payload = client.get("/").json()
    assert payload["code"] == 0
    assert payload["data"]["health"] == "/api/v1/health"


def test_unknown_path_returns_frozen_error_code():
    """HTTP 404 映射到冻结错误码 40400。"""
    response = client.get("/api/v1/not-exist")
    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == 40400
    assert set(payload.keys()) == {"code", "message", "data", "traceId"}


def test_validation_error_returns_40000():
    """请求体缺字段 -> 400 / 40000。"""
    response = client.post("/api/v1/sales/chat", json={"message": "缺少 conversationId"})
    assert response.status_code == 400
    payload = response.json()
    assert payload["code"] == 40000
    assert payload["data"]


def test_placeholder_endpoint_reports_unimplemented():
    """领域接口占位：统一错误结构 + 真实 HTTP 状态。"""
    response = client.post(
        "/api/v1/teaching/ask",
        json={"conversationId": "conv_test_0001", "studentId": "stu_1001", "message": "什么是闭包？"},
    )
    assert response.status_code == 500
    payload = response.json()
    assert payload["code"] == 50000
    assert "组员3" in payload["message"]


def test_openapi_schema_is_generated():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/health" in paths
    assert "/api/v1/sales/chat" in paths
    assert "/api/v1/practice/start" in paths
    assert "/api/v1/teaching/ask" in paths
    assert "/api/v1/analytics/student/{student_id}" in paths
