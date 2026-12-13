"""确定性统计口径测试，不依赖数据库、网络或真实 LLM。

本文件中的测试都只调用 domain 纯函数：

1. 输入是自己构造的 AnswerFact 或 AnalyticsSnapshot；
2. 输出直接与预期结果比较；
3. 不需要启动 MySQL，也不会调用 DeepSeek。

这样测试失败时，可以快速判断问题来自统计规则，而不是数据库或模型服务。
单独运行时使用：

    python -B -m pytest --noconftest -p no:cacheprovider \
        contexts/learning_analytics/tests/test_statistics.py -q
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from typing import cast

from contexts.learning_analytics.domain.models import AnalyticsSnapshot, AnswerFact
from contexts.learning_analytics.domain.statistics import (
    accuracy,
    day,
    fallback,
    last_active,
    pct,
    profile,
    report,
    sub_avg,
    trend,
    weak,
)


def answer(
    *,
    question_type: str = "multi_choice",
    correct: bool = True,
    score: float = 1.0,
    when: datetime = datetime(2026, 12, 9, 10, 0),
    chapter_id: str | None = "cha-1",
    chapter_title: str | None = "Go 基础",
    question_text: str | None = None,
) -> AnswerFact:
    """构造一条作答事实，减少每个测试重复写完整字段。

    参数都有业务上合理的默认值：
    - 默认是答对的多选题；
    - 默认得到 1 分；
    - 默认属于本章测试使用的 Go 基础章节。

    测试只需要修改与当前场景有关的参数，例如把 correct 改成 False，
    或在主观题测试中传入 short_answer。
    """
    return AnswerFact(
        question_type=question_type,
        is_correct=correct,
        score=score,
        answered_at=when,
        chapter_id=chapter_id,
        chapter_title=chapter_title,
        question_text=question_text,
    )


class Once:
    """只允许被遍历一次的测试容器。

    report() 正确实现单次遍历时可以通过；如果内部重新调用 profile、trend
    或 weak 并重复迭代同一输入，第二次遍历会立即失败。
    """

    def __init__(self, facts: list[AnswerFact]) -> None:
        self.facts = facts
        self.calls = 0

    def __iter__(self) -> Iterator[AnswerFact]:
        self.calls += 1
        if self.calls > 1:
            raise AssertionError("作答记录被重复遍历")
        return iter(self.facts)


def test_accuracy_empty_and_mixed() -> None:
    """验证正确率没有样本时返回 None，有样本时按题目数量直接计算。

    第二个断言共 3 条作答，其中 1 条答对，所以结果应为 1 / 3 = 0.3333。
    这同时防止把“没有任何作答”错误地算成 0% 正确率。
    """
    assert accuracy([]) is None
    assert accuracy([answer(correct=True), answer(correct=False), answer(correct=False)]) == 0.3333


def test_sub_avg_uses_only_two_types() -> None:
    """验证主观题均分只接收论述题和场景题。

    前两条数据分别是 0.5 分场景题和 1.0 分论述题，真正进入平均分的是
    1.5 / 2 = 0.75。后两条客观题故意都设成 0 分，如果实现错误地把它们
    算进去，结果会明显低于 0.75，测试就会立即失败。
    """
    facts = [
        answer(question_type="short_answer", score=0.5),
        answer(question_type="scenario", score=1.0),
        answer(question_type="multi_choice", score=0.0),
        answer(question_type="code_fill", score=0.0),
    ]

    assert sub_avg(facts) == 0.75
    assert sub_avg([answer(question_type="multi_choice")]) is None


def test_last_active_uses_later_time() -> None:
    """验证最近活跃时间取视频时间和作答时间中的最大值。

    第一次传入的最近作答时间是 19:30，晚于 18:00 的视频完成时间；
    第二次移除 19:30 的作答后，视频时间应成为最近活跃时间；
    第三次两边都没有数据，应返回 None。
    """
    video_time = datetime(2026, 12, 9, 18, 0)
    earlier_answer = answer(when=datetime(2026, 12, 9, 17, 0))
    later_answer = answer(when=datetime(2026, 12, 9, 19, 30))

    assert last_active(video_time, [earlier_answer, later_answer]) == datetime(2026, 12, 9, 19, 30)
    assert last_active(video_time, [earlier_answer]) == video_time
    assert last_active(None, []) is None


def test_profile_empty_uses_zero_and_null() -> None:
    """验证空画像必须区分“计数为 0”和“指标未知”。

    已购课程、视频数量属于基数，没有数据就是确定的 0；
    正确率、主观题均分、最近活跃时间没有样本，必须返回 None。
    如果这里统一返回 0，前端会把“尚未作答”误显示成“答对率 0%”。
    """
    result = profile("stu_1001", AnalyticsSnapshot())

    assert result.student_id == "stu_1001"
    assert result.course_count == 0
    assert result.completed_video_count == 0
    assert result.total_video_count == 0
    assert result.overall_accuracy is None
    assert result.subjective_avg_score is None
    assert result.last_active_at is None


def test_day_boundary_at_utc_1600() -> None:
    """验证中国时区自然日的午夜边界。

    数据库时间按 UTC 保存。UTC 16:00 正好等于中国时间次日 00:00，
    因此前一个时间仍属于 12 月 9 日，后一个时间必须变成 12 月 10 日。
    """
    assert day(datetime(2026, 12, 9, 15, 59, 59)) == "2026-12-09"
    assert day(datetime(2026, 12, 9, 16, 0, 0)) == "2026-12-10"


def test_trend_groups_and_sorts() -> None:
    """验证趋势按“章节 + 中国日期”分组，并排除无章节作答。

    cha-b 共有 3 条作答：
    - 15:59:59 答对，属于 12 月 9 日；
    - 16:00 答错，属于 12 月 10 日；
    - 16:01 答对，属于 12 月 10 日。

    因此 cha-b 应生成两个点：12 月 9 日正确率 1.0，12 月 10 日正确率 0.5。
    cha-a 用于验证同一天不同章节会产生独立 series；最后一条 chapter_id=None
    的作答用于防止系统猜测章节归属。
    """
    facts = [
        answer(
            correct=True,
            when=datetime(2026, 12, 9, 15, 59, 59),
            chapter_id="cha-b",
            chapter_title="并发",
        ),
        answer(correct=False, when=datetime(2026, 12, 9, 16, 0, 0), chapter_id="cha-b", chapter_title="并发"),
        answer(correct=True, when=datetime(2026, 12, 9, 16, 1, 0), chapter_id="cha-b", chapter_title="并发"),
        answer(correct=True, when=datetime(2026, 12, 9, 16, 2, 0), chapter_id="cha-a", chapter_title="基础"),
        answer(chapter_id=None, chapter_title=None),
    ]

    points = trend(facts)

    assert [(point.date, point.chapter_id, point.accuracy) for point in points] == [
        ("2026-12-09", "cha-b", 1.0),
        ("2026-12-10", "cha-a", 1.0),
        ("2026-12-10", "cha-b", 0.5),
    ]


def test_weak_order_and_limit() -> None:
    """验证薄弱点过滤、并列排序和最多三个的截断规则。

    构造数据后各章节结果为：
    - A：1 / 4，正确率 0.25；
    - B：2 / 4，正确率 0.50；
    - C：1 / 2，正确率 0.50；
    - D：3 / 5，正确率 0.60。

    所以 D 在边界上必须排除。B 和 C 正确率相同，但 B 的作答样本更多，
    按“作答数降序”应排在 C 前面。最终只能返回 A、B、C 三项。
    """
    facts = [
        # A：3 错 1 对，正确率 25%。
        *[answer(correct=False, chapter_id="cha-a", chapter_title="A") for _ in range(3)],
        answer(correct=True, chapter_id="cha-a", chapter_title="A"),
        # B：index=0,2 答对，index=1,3 答错，所以是 2 对 2 错。
        *[answer(correct=index % 2 == 0, chapter_id="cha-b", chapter_title="B") for index in range(4)],
        # C：1 对 1 错，正确率 50%，用于验证与 B 的稳定并列排序。
        answer(correct=True, chapter_id="cha-c", chapter_title="C"),
        answer(correct=False, chapter_id="cha-c", chapter_title="C"),
        # D：前 3 条答对、后 2 条答错，正确率恰好 60%，不能判为薄弱点。
        *[answer(correct=index < 3, chapter_id="cha-d", chapter_title="D") for index in range(5)],
    ]

    weak_points = weak(facts)

    assert [point.chapter_id for point in weak_points] == ["cha-a", "cha-b", "cha-c"]
    assert [point.accuracy for point in weak_points] == [0.25, 0.5, 0.5]
    assert [point.answer_count for point in weak_points] == [4, 4, 2]
    assert all(point.accuracy < 0.6 for point in weak_points)
    assert "多选题答错 3/4" in weak_points[0].reason
    assert "先梳理概念区别" in weak_points[0].reason


def test_weak_excludes_exact_60_percent() -> None:
    """单独验证严格小于 60% 的业务边界。

    3 对 2 错得到 3 / 5 = 0.60。需求使用的是“小于 60%”，
    因此恰好 60% 不是薄弱点，返回值必须是空 tuple。
    """
    facts = [
        answer(correct=True, chapter_id="cha-1", chapter_title="边界"),
        answer(correct=True, chapter_id="cha-1", chapter_title="边界"),
        answer(correct=True, chapter_id="cha-1", chapter_title="边界"),
        answer(correct=False, chapter_id="cha-1", chapter_title="边界"),
        answer(correct=False, chapter_id="cha-1", chapter_title="边界"),
    ]

    assert weak(facts) == ()


def test_missing_chapter_skips_trend_and_weak() -> None:
    """验证没有章节归属的作答不能进入按章节统计。

    这条作答虽然确实答错了，但 chapter_id 为空。系统无法判断它属于哪一章，
    正确做法是排除，而不是把 chapter_id 写成一个假值。
    """
    facts = [answer(correct=False, chapter_id=None, chapter_title=None)]

    assert trend(facts) == ()
    assert weak(facts) == ()


def test_fallback_uses_percentage() -> None:
    """验证兜底文案会把接口比率转换成用户容易理解的百分比。

    接口内部 accuracy=0.45，用户看到的必须是 45%，不能直接输出 0.45%。
    66.7% 用于验证四位小数经过百分比转换后只保留一位展示小数。
    """
    assert pct(0.45) == "45%"
    assert pct(0.6667) == "66.7%"
    assert fallback("并发编程", 0.45) == (
        "章节「并发编程」正确率 45%，建议回看对应视频并加强练习"
    )


def test_weak_reason_contains_type_detail_and_ordered_plan() -> None:
    """兜底建议应指出具体题型问题，并给出有顺序的两个动作。"""
    facts = [
        answer(question_type="multi_choice", correct=False),
        answer(question_type="multi_choice", correct=False),
        answer(question_type="short_answer", correct=False, score=0.5),
    ]

    point = weak(facts)[0]

    assert "多选题答错 2/2" in point.reason
    assert "先梳理概念区别" in point.reason
    assert point.type_stats[0].question_type == "multi_choice"
    assert point.recent_count == 3


def test_weak_reason_uses_course_specific_topics() -> None:
    """不同课程错题主题应进入薄弱点，并改变离线兜底建议。"""
    transformer = weak(
        [
            answer(
                correct=False,
                question_text="Transformer 自注意力中的 Query、Key、Value 如何计算？",
            )
        ]
    )[0]
    go = weak(
        [
            answer(
                correct=False,
                question_text="goroutine 与 channel 的阻塞和关闭规则是什么？",
            )
        ]
    )[0]

    assert "自注意力" in " ".join(transformer.topics)
    assert "goroutine" in " ".join(go.topics)
    assert transformer.reason != go.reason
    assert "Query" in transformer.reason
    assert "goroutine" in go.reason


def test_report_contains_three_blocks() -> None:
    """验证 report 能一次组装画像、趋势和薄弱点三块结果。

    这条测试更接近最终 API 用例：
    - 画像包含课程和视频计数；
    - 2 条作答来自不同章节，因此产生 2 个趋势点；
    - 只有 cha-1 是不及格的 0% 章节，因此只返回 1 个薄弱点。
    """
    snapshot = AnalyticsSnapshot(
        course_count=2,
        completed_video_count=3,
        total_video_count=5,
        last_video_completed_at=datetime(2026, 12, 9, 19, 0),
        answers=(
            answer(question_type="short_answer", correct=False, score=0.5, chapter_id="cha-1"),
            answer(correct=True, chapter_id="cha-2", chapter_title="测试"),
        ),
    )

    result = report("stu_1001", snapshot)

    assert result.profile.course_count == 2
    assert result.profile.overall_accuracy == 0.5
    assert result.profile.subjective_avg_score == 0.5
    assert len(result.trend) == 2
    assert len(result.weak_points) == 1
    assert result.weak_points[0].chapter_id == "cha-1"


def test_report_scans_answers_once() -> None:
    """验证报告统计只遍历作答记录一次，避免画像和趋势重复扫全量数据。"""
    source = Once(
        [
            answer(correct=True, chapter_id="cha-a", chapter_title="基础"),
            answer(correct=False, chapter_id="cha-b", chapter_title="并发"),
        ]
    )
    snapshot = AnalyticsSnapshot(
        answers=cast(tuple[AnswerFact, ...], source),
    )

    result = report("stu_once", snapshot)

    assert source.calls == 1
    assert result.profile.overall_accuracy == 0.5
    assert len(result.trend) == 2
    assert len(result.weak_points) == 1


def test_empty_report_returns_empty_lists() -> None:
    """验证完全没有学习记录时返回空趋势和空薄弱点。

    领域层使用不可变 tuple，因此空结果写作 ()。接口层稍后会把它们序列化成
    JSON 空数组 []，前端据此展示 empty 状态。
    """
    result = report("stu_empty", AnalyticsSnapshot())

    assert result.trend == ()
    assert result.weak_points == ()
