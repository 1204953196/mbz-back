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
from contexts.learning_analytics.application.get_analytics import GetAnalytics
from contexts.learning_analytics.domain.models import (
    LearningProfile,
    MasteryTrendPoint,
    StudentAnalyticsReport,
    TypeStat,
    WeakPoint,
)
from contexts.learning_analytics.infrastructure.catalog import CourseCatalogClient
from contexts.learning_analytics.interface.dependencies import get_service
from shared.infrastructure.llm.fake import FakeLLMAdapter


class Service:
    """模拟应用用例，接口测试只关心 HTTP 转换。"""

    def __init__(self, result: StudentAnalyticsReport) -> None:
        self.result = result
        self.ids: list[str] = []

    def run(self, student_id: str) -> StudentAnalyticsReport:
        self.ids.append(student_id)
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
                type_stats=(
                    TypeStat(
                        question_type="multi_choice",
                        right=1,
                        total=2,
                        score_sum=1.0,
                        accuracy=0.5,
                        average_score=0.5,
                    ),
                ),
            ),
        ),
    )


def build_service(session: Any, llm: Any, token: str | None = None) -> GetAnalytics:
    """驱动一次依赖装配。

    `get_service` 是 yield 依赖（带 token 时要在请求结束时关闭上游客户端），
    直接调用得到的是生成器，测试里取第一项后立即关闭即可。
    """
    generator = get_service(session, llm, token)
    try:
        return next(generator)
    finally:
        generator.close()


def test_dependency_reuses_reason_cache() -> None:
    """连续两次装配必须共享同一个归因缓存，确保跨请求命中。"""
    session = Mock()
    llm = FakeLLMAdapter()

    first = build_service(session, llm)
    second = build_service(session, llm)

    assert first.reasoner.cache is second.reasoner.cache


def test_dependency_uses_catalog_only_when_token_is_given() -> None:
    """带课程平台 token 时接真实接口；不带时保持只读本地缓存。"""
    session = Mock()
    llm = FakeLLMAdapter()

    offline = build_service(session, llm)
    online = build_service(session, llm, "course-token")

    assert offline.store.source.catalog is None
    assert isinstance(online.store.source.catalog, CourseCatalogClient)


def test_board_returns_camel_case_contract(api: tuple[TestClient, FastAPI]) -> None:
    """验证统一外层响应、camelCase 字段和带时区的最近活跃时间。"""
    client, test_app = api
    service = Service(report())
    test_app.dependency_overrides[get_service] = lambda: service

    response = client.get("/api/v1/analytics/student/stu_lgs")

    assert response.status_code == 200
    # 路径占位符必须用 studentId 绑定到 student_id
    assert service.ids == ["stu_lgs"]
    payload: dict[str, Any] = response.json()
    assert payload["code"] == 0
    data = payload["data"]
    assert data["profile"]["courseCount"] == 1
    assert data["profile"]["overallAccuracy"] == 0.5
    assert data["profile"]["lastActiveAt"] == "2026-12-10T19:30:00+08:00"
    assert data["trend"][0]["chapterId"] == "cha-a"
    assert data["weakPoints"][0]["chapterId"] == "cha-a"
    assert data["weakPoints"][0]["typeStats"] == [
        {"questionType": "multi_choice", "right": 1, "total": 2, "accuracy": 0.5, "averageScore": 0.5}
    ]


def test_board_returns_empty_profile_for_unsynchronized_student(
    api: tuple[TestClient, FastAPI],
) -> None:
    """本地未同步的学生返回 200 + 空画像，由前端显示 empty 态而不是报错。"""
    client, test_app = api
    empty = StudentAnalyticsReport(
        profile=LearningProfile(
            student_id="stu_new",
            course_count=0,
            completed_video_count=0,
            total_video_count=0,
            overall_accuracy=None,
            subjective_avg_score=None,
            last_active_at=None,
        )
    )
    test_app.dependency_overrides[get_service] = lambda: Service(empty)

    response = client.get("/api/v1/analytics/student/stu_new")

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["profile"] == {
        "studentId": "stu_new",
        "courseCount": 0,
        "completedVideoCount": 0,
        "totalVideoCount": 0,
        "overallAccuracy": None,
        "subjectiveAvgScore": None,
        "lastActiveAt": None,
    }
    assert data["trend"] == []
    assert data["weakPoints"] == []
