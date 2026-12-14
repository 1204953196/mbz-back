"""学情 application 用例测试，不连接 MySQL、网络或真实 LLM。

Fake 对象只实现领域端口需要的方法。测试重点是编排顺序和失败隔离，
而不是重复验证 domain 中已经覆盖过的统计公式。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime

from contexts.learning_analytics.application import get_analytics as module
from contexts.learning_analytics.application.get_analytics import GetAnalytics
from contexts.learning_analytics.domain.models import AnalyticsSnapshot, AnswerFact, WeakPoint
from shared.common.exception.base import LLMUnavailableException


class Store:
    """按学生 ID 返回预设快照；None 模拟“本地还没同步的学生”，应返回空画像。"""

    def __init__(self, data: dict[str, AnalyticsSnapshot | None]) -> None:
        self.data = data
        self.ids: list[str] = []

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        self.ids.append(student_id)
        return self.data.get(student_id)


class Reasoner:
    """模拟 LLM 归因端口，可返回映射或抛出服务不可用异常。"""

    def __init__(
        self,
        data: Mapping[str, str] | None = None,
        *,
        fail: bool = False,
    ) -> None:
        self.data = data or {}
        self.fail = fail
        self.calls = 0
        self.points: Sequence[WeakPoint] = ()

    def attribute(self, points: Sequence[WeakPoint]) -> Mapping[str, str]:
        self.calls += 1
        self.points = points
        if self.fail:
            raise LLMUnavailableException()
        return self.data


def fact(correct: bool, chapter_id: str, title: str) -> AnswerFact:
    """构造一条作答事实，避免每个用例重复填写相同字段。"""
    return AnswerFact(
        question_type="multi_choice",
        is_correct=correct,
        score=1.0 if correct else 0.0,
        answered_at=datetime(2026, 12, 10, 10, 0),
        chapter_id=chapter_id,
        chapter_title=title,
    )


def test_unsynchronized_student_returns_empty_report() -> None:
    """本地还没有学生事实时返回空画像，不返回 404，也不调用 LLM。

    课程平台已登录、本地尚未同步是正常状态；计数为 0、比率为 null，
    前端显示 empty 态与 "—"。
    """
    reasoner = Reasoner()
    use_case = GetAnalytics(Store({}), reasoner)

    result = use_case.run("stu_missing")

    assert result.profile.student_id == "stu_missing"
    assert result.profile.course_count == 0
    assert result.profile.completed_video_count == 0
    assert result.profile.total_video_count == 0
    assert result.profile.overall_accuracy is None
    assert result.profile.subjective_avg_score is None
    assert result.profile.last_active_at is None
    assert result.trend == ()
    assert result.weak_points == ()
    assert reasoner.calls == 0


def test_no_weak_points_skips_llm() -> None:
    """全部答对时没有薄弱点，归因端口一次都不能调用。"""
    snapshot = AnalyticsSnapshot(
        answers=(
            fact(True, "cha-a", "基础"),
            fact(True, "cha-b", "进阶"),
        )
    )
    reasoner = Reasoner({"cha-a": "不应被使用"})
    use_case = GetAnalytics(Store({"stu_ok": snapshot}), reasoner)

    result = use_case.run("stu_ok")

    assert result.weak_points == ()
    assert reasoner.calls == 0


def test_llm_reason_replaces_fallback() -> None:
    """合法 LLM 归因可以直接替换领域层生成的兜底建议。"""
    snapshot = AnalyticsSnapshot(answers=(fact(False, "cha-a", "基础"),))
    reasoner = Reasoner({"cha-a": "先复习基础概念，再做两道同类题。"})
    use_case = GetAnalytics(Store({"stu_weak": snapshot}), reasoner)

    result = use_case.run("stu_weak")

    assert reasoner.calls == 1
    # 传给 LLM 的是替换前的 WeakPoint，旧 reason 仍是兜底文案；
    # 应用层通过 replace 生成新对象，不应原地修改传入端口的数据。
    assert [point.chapter_id for point in reasoner.points] == ["cha-a"]
    assert result.weak_points[0].reason == "先复习基础概念，再做两道同类题。"


def test_blank_reason_keeps_fallback() -> None:
    """LLM 返回空白文本时，当前章节仍要有可展示的兜底说明。"""
    snapshot = AnalyticsSnapshot(answers=(fact(False, "cha-a", "基础"),))
    use_case = GetAnalytics(
        Store({"stu_weak": snapshot}),
        Reasoner({"cha-a": "  \n  "}),
    )

    result = use_case.run("stu_weak")

    reason = result.weak_points[0].reason
    assert reason == (
        "知识点「基础」正确率 0%（仅 1 题）。样本太少，暂不能判断真实掌握度，"
        "建议先认真、完整地观看本章内容，再做一组练习积累数据。"
    )


def test_llm_failure_keeps_profile_and_trend() -> None:
    """LLM 异常只能影响建议文本，画像和趋势必须照常返回。"""
    snapshot = AnalyticsSnapshot(
        course_count=1,
        completed_video_count=2,
        total_video_count=3,
        answers=(
            fact(True, "cha-a", "基础"),
            fact(False, "cha-b", "并发"),
        ),
    )
    reasoner = Reasoner(fail=True)
    use_case = GetAnalytics(Store({"stu_weak": snapshot}), reasoner)

    result = use_case.run("stu_weak")

    assert result.profile.course_count == 1
    assert result.profile.overall_accuracy == 0.5
    assert len(result.trend) == 2
    assert len(result.weak_points) == 1
    reason = result.weak_points[0].reason
    assert reason == (
        "知识点「并发」正确率 0%（仅 1 题）。样本太少，暂不能判断真实掌握度，"
        "建议先认真、完整地观看本章内容，再做一组练习积累数据。"
    )


def test_success_writes_metrics_without_identity(monkeypatch) -> None:
    """性能日志应包含数据规模和耗时，但不能包含学生 ID 等身份信息。"""

    class Log:
        def __init__(self) -> None:
            self.event = ""
            self.values: dict[str, object] = {}

        def info(self, event: str, **values: object) -> None:
            self.event = event
            self.values = values

    log = Log()
    monkeypatch.setattr(module, "logger", log)
    snapshot = AnalyticsSnapshot(
        course_count=1,
        answers=(fact(True, "cha-a", "基础"),),
    )

    GetAnalytics(Store({"stu_private_id": snapshot}), Reasoner()).run("stu_private_id")

    assert log.event == "event=analytics_completed"
    assert set(log.values) == {
        "analytics_version",
        "load_ms",
        "total_ms",
        "answers",
        "trend_points",
        "weak_points",
        "low_sample_points",
    }
    assert log.values["analytics_version"] == "v1"
    assert log.values["low_sample_points"] == 0
    assert "stu_private_id" not in str(log.values)


def test_log_counts_low_sample_weak_points(monkeypatch) -> None:
    """只有一道题的薄弱章节应计入低样本数量，但不改变薄弱点结果。"""

    class Log:
        def info(self, event: str, **values: object) -> None:
            self.values = values

    log = Log()
    monkeypatch.setattr(module, "logger", log)
    snapshot = AnalyticsSnapshot(
        answers=(fact(False, "cha-a", "基础"),),
    )

    result = GetAnalytics(
        Store({"stu_small": snapshot}),
        Reasoner({"cha-a": "先复习基础概念。"}),
    ).run("stu_small")

    assert len(result.weak_points) == 1
    assert log.values["low_sample_points"] == 1
