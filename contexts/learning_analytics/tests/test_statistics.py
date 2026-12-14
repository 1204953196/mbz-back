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
from datetime import datetime, timedelta
from typing import cast

from contexts.learning_analytics.domain.constants import TREND_POINT_LIMIT_PER_CHAPTER
from contexts.learning_analytics.domain.models import AnalyticsSnapshot, AnswerFact, TypeStat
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
    course_id: str | None = "course-1",
    course_title: str | None = "Go 实战",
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
        course_id=course_id,
        course_title=course_title,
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
    result = profile("test_student_path_param", AnalyticsSnapshot())

    assert result.student_id == "test_student_path_param"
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


def test_trend_carries_module_for_grouping() -> None:
    """趋势点必须自带模块归属，前端才能按「模块切换按钮」分组。

    三门课各有两个知识点，同一天作答：分组按课程走，同一课程内再按知识点
    区分。模块名缺失时退化为空串，前端归入「未归属」，不能因为取不到课程名
    就把趋势点丢掉。
    """
    facts = [
        answer(
            when=datetime(2026, 12, 9, 10, 0),
            chapter_id="v-a1",
            chapter_title="课程A · 知识点1",
            course_id="course-a",
            course_title="课程A",
        ),
        answer(
            correct=False,
            when=datetime(2026, 12, 9, 10, 5),
            chapter_id="v-a2",
            chapter_title="课程A · 知识点2",
            course_id="course-a",
            course_title="课程A",
        ),
        answer(
            when=datetime(2026, 12, 9, 11, 0),
            chapter_id="v-b1",
            chapter_title="课程B · 知识点1",
            course_id="course-b",
            course_title="课程B",
        ),
        answer(
            when=datetime(2026, 12, 9, 12, 0),
            chapter_id="v-x",
            chapter_title="孤儿知识点",
            course_id=None,
            course_title=None,
        ),
    ]

    points = trend(facts)

    assert [(point.course_id, point.course_title, point.chapter_id) for point in points] == [
        ("", "", "v-x"),
        ("course-a", "课程A", "v-a1"),
        ("course-a", "课程A", "v-a2"),
        ("course-b", "课程B", "v-b1"),
    ]


def test_weak_points_carry_module() -> None:
    """薄弱点同样带模块归属，卡片才能跟随切换过滤。"""
    facts = [
        answer(
            correct=False,
            chapter_id="v-a1",
            chapter_title="课程A · 知识点1",
            course_id="course-a",
            course_title="课程A",
        ),
        answer(
            correct=False,
            chapter_id="v-b1",
            chapter_title="课程B · 知识点1",
            course_id="course-b",
            course_title="课程B",
        ),
    ]

    points = weak(facts)

    assert {(point.course_id, point.course_title) for point in points} == {
        ("course-a", "课程A"),
        ("course-b", "课程B"),
    }


def test_trend_keeps_latest_days_per_chapter() -> None:
    """每章节只保留最近 30 个自然日，截断必须发生在排序之后。"""
    facts = [
        answer(
            correct=True,
            when=datetime(2026, 1, 1) + timedelta(days=index),
            chapter_id="cha-a",
            chapter_title="A",
        )
        for index in range(40)
    ]

    points = trend(facts)

    assert len(points) == TREND_POINT_LIMIT_PER_CHAPTER
    assert points[0].date == "2026-01-11"
    assert points[-1].date == "2026-02-09"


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
    assert weak_points[0].reason == (
        "知识点「A」正确率 25%（4 题答对 1 题），"
        "其中多选题最弱（25%，4 题对 1 题）。"
        "建议重看这个知识点的课件，再从基础题开始练起。"
    )
    assert weak_points[0].type_stats[0].accuracy == 0.25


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


def test_weak_limit_applies_per_course_not_global() -> None:
    """薄弱点按课程分组各取前 3，而不是全局只取 3 个。

    看板按模块切换展示，全局截断会让某门课排不进总榜前 3，切到该模块时
    右侧空白、还误显示「没有薄弱点」的表扬空态。分组后每门课都保有自己的
    薄弱点，且组内仍按正确率升序、作答数降序排序。
    """
    # A 课三个薄弱点（正确率 0.2 / 0.4 / 0.4），B 课一个薄弱点（0.5）。
    facts = [
        *[
            answer(correct=False, chapter_id="a1", chapter_title="A 最弱", course_id="course-a")
            for _ in range(4)
        ],
        answer(correct=True, chapter_id="a1", chapter_title="A 最弱", course_id="course-a"),
        *[
            answer(correct=False, chapter_id="a2", chapter_title="A 次弱", course_id="course-a")
            for _ in range(3)
        ],
        *[
            answer(correct=True, chapter_id="a2", chapter_title="A 次弱", course_id="course-a")
            for _ in range(2)
        ],
        *[
            answer(correct=False, chapter_id="a3", chapter_title="A 第三", course_id="course-a")
            for _ in range(3)
        ],
        *[
            answer(correct=True, chapter_id="a3", chapter_title="A 第三", course_id="course-a")
            for _ in range(2)
        ],
        answer(correct=False, chapter_id="b1", chapter_title="B 唯一", course_id="course-b"),
        answer(correct=True, chapter_id="b1", chapter_title="B 唯一", course_id="course-b"),
    ]

    weak_points = weak(facts)

    # 全局截断只剩 3 个（全是 A 课），B 课会被挤掉；分组后应是 A 课 3 + B 课 1。
    assert [point.chapter_id for point in weak_points] == ["a1", "a2", "a3", "b1"]
    assert [point.course_id for point in weak_points] == [
        "course-a", "course-a", "course-a", "course-b"
    ]
    assert weak_points[3].accuracy == 0.5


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
        "知识点「并发编程」正确率 45%。建议先回看该知识点的课件，再完成 2 道同类题复盘。"
    )


def test_weak_reason_uses_required_fallback_template() -> None:
    """兜底文案必须是需求文档给的模板，题型明细只进 typeStats 与 LLM 提示。"""
    facts = [
        answer(question_type="multi_choice", correct=False, score=0.0),
        answer(question_type="multi_choice", correct=False, score=0.0),
        answer(question_type="short_answer", correct=False, score=0.5),
    ]

    point = weak(facts)[0]

    assert point.reason == (
        "知识点「Go 基础」正确率 0%（3 题答对 0 题），"
        "其中多选题最弱（0%，2 题对 0 题）。"
        "建议重看这个知识点的课件，再从基础题开始练起。"
    )
    assert [item.question_type for item in point.type_stats] == ["multi_choice", "short_answer"]
    objective, subjective = point.type_stats
    assert (objective.right, objective.total, objective.accuracy) == (0, 2, 0.0)
    assert objective.average_score == 0.0
    assert subjective.average_score == 0.5
    assert point.recent_count == 3


def test_fallback_degrades_by_available_detail() -> None:
    """兜底文案按数据可得性分四档降级，且每档都可复现。

    A 档：题型明细 + 错题主题 + 近期下滑，信息最全；
    B 档：有题型明细但无错题主题；
    C 档：只有总量；
    D 档：作答不足 3 题，先提示积累数据。
    """
    stats = (
        TypeStat(
            question_type="multi_choice",
            right=2,
            total=8,
            score_sum=2.0,
            accuracy=0.25,
            average_score=0.25,
        ),
        TypeStat(
            question_type="single_choice",
            right=6,
            total=10,
            score_sum=6.0,
            accuracy=0.6,
            average_score=0.6,
        ),
    )

    full = fallback(
        "并发编程",
        0.45,
        answer_count=18,
        correct_count=8,
        type_stats=stats,
        topics=("并发调度", "通道缓冲"),
        recent_accuracy=0.2,
        recent_count=5,
    )
    assert full == (
        "知识点「并发编程」正确率 45%（18 题答对 8 题，最近 5 题仅 20%），"
        "其中多选题最弱（25%，8 题对 2 题）。"
        "建议先回看该知识点的课件，再完成 2 道多选题复盘。"
    )

    without_topics = fallback(
        "并发编程",
        0.45,
        answer_count=18,
        correct_count=8,
        type_stats=stats,
    )
    assert without_topics == (
        "知识点「并发编程」正确率 45%（18 题答对 8 题），"
        "其中多选题最弱（25%，8 题对 2 题）。"
        "建议先回看该知识点的课件，再完成 2 道多选题复盘。"
    )

    only_total = fallback("并发编程", 0.45, answer_count=18, correct_count=8)
    assert only_total == (
        "知识点「并发编程」正确率 45%（18 题答对 8 题）。"
        "建议先回看该知识点的课件，再完成 2 道同类题复盘。"
    )

    too_few = fallback("并发编程", 0.0, answer_count=2, correct_count=0)
    assert too_few == (
        "知识点「并发编程」正确率 0%（仅 2 题）。样本太少，暂不能判断真实掌握度，"
        "建议先认真、完整地观看本章内容，再做一组练习积累数据。"
    )


def test_fallback_advice_follows_accuracy_band() -> None:
    """动作强度随正确率分档：越薄弱越靠前，临界区才做错题复盘。"""
    assert fallback("章节", 0.2).endswith("建议重看这个知识点的课件，再从基础题开始练起。")
    assert fallback("章节", 0.45).endswith("建议先回看该知识点的课件，再完成 2 道同类题复盘。")
    assert fallback("章节", 0.55).endswith("建议先做错题复盘，再完成 1 组同知识点练习。")


def test_weak_points_keep_truncated_topics_for_attribution() -> None:
    """错题主题仍保留在接口字段里供 LLM 归因，但不再拼进兜底文案。"""
    transformer = weak(
        [
            answer(
                correct=False,
                question_text="Transformer 自注意力中的 Query、Key、Value 如何计算？",
            )
            for _ in range(3)
        ]
    )[0]
    go = weak(
        [
            answer(
                correct=False,
                question_text="goroutine 与 channel 的阻塞和关闭规则是什么？",
            )
            for _ in range(3)
        ]
    )[0]

    assert "自注意力" in " ".join(transformer.topics)
    assert "goroutine" in " ".join(go.topics)
    # 题干不是主题词，写进文案会出现半句话，因此 reason 只由确定性统计拼装。
    assert "错题涉及" not in transformer.reason
    assert "错题涉及" not in go.reason
    assert "…" not in transformer.reason
    assert len(transformer.reason) < 120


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

    result = report("test_student_path_param", snapshot)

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


def test_sample_splits_practice_and_chapter_exam() -> None:
    """答题样本必须把自主练习和章节考试分开统计，合计仍为全部已判分作答。"""
    facts = [
        answer(correct=True),
        AnswerFact(
            question_type="multi_choice",
            is_correct=False,
            score=0.0,
            answered_at=datetime(2026, 12, 9, 10, 0),
            chapter_id="cha-1",
            chapter_title="Go 基础",
            session_type="chapter_exam",
        ),
    ]

    result = report("stu_sample", AnalyticsSnapshot(answers=tuple(facts)))

    assert result.sample.total_answers == 2
    assert result.sample.correct_answers == 1
    assert result.sample.practice_answers == 1
    assert result.sample.practice_accuracy == 1.0
    assert result.sample.exam_answers == 1
    assert result.sample.exam_correct == 0
    assert result.sample.exam_accuracy == 0.0


def test_empty_report_returns_empty_lists() -> None:
    """验证完全没有学习记录时返回空趋势和空薄弱点。

    领域层使用不可变 tuple，因此空结果写作 ()。接口层稍后会把它们序列化成
    JSON 空数组 []，前端据此展示 empty 状态。
    """
    result = report("stu_empty", AnalyticsSnapshot())

    assert result.trend == ()
    assert result.weak_points == ()
