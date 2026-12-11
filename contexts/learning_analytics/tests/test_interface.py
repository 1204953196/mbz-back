"""学情 HTTP 接口测试，使用依赖替换实现离线验证。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.handlers import register_exception_handlers
from api.routes.analytics import router
from contexts.learning_analytics.domain.models import (
    LearningProfile,
    MasteryTrendPoint,
    StudentAnalyticsReport,
    WeakPoint,
)
from contexts.learning_analytics.interface.dependencies import get_service
from shared.common.exception.base import NotFoundException
from shared.infrastructure.llm.fake import FakeLLMAdapter


class Service:
    """模拟应用用例，接口测试只关心 HTTP 转换。"""

    def __init__(self, result: StudentAnalyticsReport | None, *, missing: bool = False) -> None:
        self.result = result
        self.missing = missing

    def run(self, student_id: str) -> StudentAnalyticsReport:
        if self.missing:
            raise NotFoundException("学生不存在")
        assert student_id == "stu_lgs"
        assert self.result is not None
        return self.result


@pytest.fixture()
def api():
    """创建只挂载学情路由的临时应用。

    不导入 api.main，因为 api.main 会聚合所有业务路由。若在学情测试中加载
    全局应用，架构检查会认为 learning_analytics 间接依赖 sales/teaching 等
    context，破坏上下文独立性。这里只验证当前模块的 HTTP 边界。
    """
    test_app = FastAPI()
    register_exception_handlers(test_app)
    test_app.include_router(router, prefix="/api/v1/analytics")
    with TestClient(test_app) as test_client:
        yield test_client, test_app
    test_app.dependency_overrides.pop(get_service, None)


def report() -> StudentAnalyticsReport:
    """构造一份紧凑但包含三块数据的领域报告。"""
    return StudentAnalyticsReport(
        profile=LearningProfile(
            student_id="stu_lgs",
            course_count=1,
            completed_video_count=2,
            total_video_count=3,
            overall_accuracy=0.5,
            subjective_avg_score=None,
            last_active_at=datetime(2026, 12, 10, 11, 30),
        ),
        trend=(
            MasteryTrendPoint(
                chapter_id="cha-a",
                chapter_title="Go 基础",
                date="2026-12-10",
                accuracy=0.5,
            ),
        ),
        weak_points=(
            WeakPoint(
                chapter_id="cha-a",
                chapter_title="Go 基础",
                accuracy=0.5,
                reason="先复习基础概念。",
                answer_count=2,
            ),
        ),
    )


def test_dependency_reuses_reason_cache() -> None:
    """连续两次装配必须共享同一个归因缓存，确保跨请求命中。"""
    session = Mock()
    llm = FakeLLMAdapter()

    first = get_service(session, llm)
    second = get_service(session, llm)

    assert first.reasoner.cache is second.reasoner.cache


def test_board_returns_camel_case_contract(api: tuple[TestClient, FastAPI]) -> None:
    """验证统一外层响应、camelCase 字段和带时区的最近活跃时间。"""
    client, test_app = api
    test_app.dependency_overrides[get_service] = lambda: Service(report())

    response = client.get("/api/v1/analytics/student/stu_lgs")

    assert response.status_code == 200
    payload: dict[str, Any] = response.json()
    assert payload["code"] == 0
    data = payload["data"]
    assert data["profile"]["courseCount"] == 1
    assert data["profile"]["overallAccuracy"] == 0.5
    assert data["profile"]["lastActiveAt"] == "2026-12-10T19:30:00+08:00"
    assert data["trend"][0]["chapterId"] == "cha-a"
    assert data["weakPoints"][0]["chapterId"] == "cha-a"


def test_board_returns_404_for_missing_student(api: tuple[TestClient, FastAPI]) -> None:
    """学生不存在时使用全局异常处理，返回真实 404 和 40400。"""
    client, test_app = api
    test_app.dependency_overrides[get_service] = lambda: Service(None, missing=True)

    response = client.get("/api/v1/analytics/student/stu_lgs")

    assert response.status_code == 404
    payload = response.json()
    assert payload["code"] == 40400
    assert payload["message"] == "学生不存在"
    assert payload["data"] is None
