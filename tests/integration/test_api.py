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


def test_teaching_ask_returns_unified_envelope():
    """领域接口：统一响应结构 + 真实 HTTP 状态。

    teaching/ask 已由组员3 实现（不再是占位接口），这里钉住"成功路径也是统一包裹"的口径：
    code=0、message="ok"、data 里有答案与溯源字段、traceId 齐全。
    错误路径的口径由 test_validation_error_returns_40000 与
    test_path_params_are_camel_case_and_reach_handler 覆盖。
    """
    response = client.post(
        "/api/v1/teaching/ask",
        json={"conversationId": "conv_test_0001", "studentId": "stu_1001", "message": "什么是闭包？"},
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["code"] == 0
    assert payload["message"] == "ok"
    assert payload["data"]["answer"]
    assert "sources" in payload["data"]
    assert "traceId" in payload


def test_openapi_schema_is_generated():
    response = client.get("/openapi.json")
    assert response.status_code == 200
    paths = response.json()["paths"]
    assert "/api/v1/health" in paths
    assert "/api/v1/sales/chat" in paths
    assert "/api/v1/practice/start" in paths
    assert "/api/v1/teaching/ask" in paths
    assert "/api/v1/analytics/student/{studentId}" in paths
    assert "/api/v1/practice/{practiceId}" in paths


def test_path_params_are_camel_case_and_reach_handler():
    """路径参数用 camelCase，且请求要能真正进到处理器（不能停在 400 参数校验）。

    背景：路径模板写成 snake_case（{practice_id}）而参数别名是 camelCase 时，
    FastAPI 会按模板名去取值并报 422 -> 被统一异常处理器转成 400，接口永远调不通。
    """
    detail = client.get("/api/v1/practice/prac_test_0001")
    assert detail.status_code == 500, "路径参数没取到值，说明模板名与别名不匹配"
    assert detail.json()["code"] == 50000

    board = client.get("/api/v1/analytics/student/stu_missing_path_param")
    assert board.status_code == 404
    assert board.json()["code"] == 40400
    assert board.json()["message"] == "学生不存在"
