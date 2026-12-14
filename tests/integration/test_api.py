"""API 骨架集成测试：健康检查、响应包裹、异常路径。"""

from __future__ import annotations

from unittest.mock import Mock

from fastapi.testclient import TestClient

from api.main import app
from api.routes.practice import PracticeIdentity, get_practice_identity, get_practice_service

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
        json={
            "conversationId": "conv_test_0001",
            "studentId": "test_student_path_param",
            "message": "什么是闭包？",
        },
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
    练习接口已要求课程平台身份，这里用依赖覆盖绕开外部鉴权，只验证路径参数接线。
    """
    service = Mock()
    service.detail.return_value = {
        "practice_id": "prac_test_0001",
        "student_id": "test_student_path_param",
        "session_type": "practice",
        "status": "submitted",
    }
    app.dependency_overrides[get_practice_identity] = lambda: PracticeIdentity("test_student_path_param")
    app.dependency_overrides[get_practice_service] = lambda: service
    try:
        detail = client.get("/api/v1/practice/prac_test_0001")
        assert detail.status_code == 200, "路径参数没取到值，说明模板名与别名不匹配"
        assert detail.json()["data"]["practiceId"] == "prac_test_0001"
        service.detail.assert_called_once_with("test_student_path_param", "prac_test_0001")
    finally:
        app.dependency_overrides.pop(get_practice_identity, None)
        app.dependency_overrides.pop(get_practice_service, None)

    board = client.get("/api/v1/analytics/student/test_student_path_param")
    # 学情语义：本地未同步的学生返回 200 + 空画像（不是 404）。
    # 无测试库时依赖失败返回 500；两者都证明路径参数已进入 handler。
    assert board.status_code in (200, 500), "路径参数没取到值，说明模板名与别名不匹配"
    assert board.json()["code"] in (0, 50000)
    if board.status_code == 200:
        assert board.json()["data"]["profile"]["studentId"] == "test_student_path_param"
