"""学情分析的确定性统计规则。

本模块不调用 LLM，不访问数据库，也不依赖其他 context。所有比率使用
答对数 / 已判分作答数计算；日期按中国标准时间 UTC+8 自然日切分。
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime

from contexts.learning_analytics.domain.constants import (
    CHINA_TZ,
    RATIO_DECIMALS,
    SUBJECTIVE_QUESTION_TYPES,
    WEAK_POINT_LIMIT,
    WEAK_POINT_THRESHOLD,
)
from contexts.learning_analytics.domain.models import (
    AnalyticsSnapshot,
    AnswerFact,
    LearningProfile,
    MasteryTrendPoint,
    StudentAnalyticsReport,
    WeakPoint,
)


def _facts(answers: Iterable[AnswerFact]) -> tuple[AnswerFact, ...]:
    """把输入固定成 tuple。

    调用方可能传入生成器。生成器只能遍历一次，如果统计过程中多次遍历，
    第二次会得到空结果。这里先转成 tuple，保证每次聚合看到的是同一批数据。
    """
    return tuple(answers)


def _rate(top: int, bottom: int) -> float | None:
    """计算 0～1 比率。

    没有分母表示没有任何样本。此时不能返回 0，因为 0 的含义是“全部答错”，
    和“尚未作答”完全不同，所以统一返回 None。
    """
    if bottom <= 0:
        return None
    return round(top / bottom, RATIO_DECIMALS)


def accuracy(answers: Iterable[AnswerFact]) -> float | None:
    """整体正确率 = 答对数 / 已判分作答数。

    这里不按练习场次计算，也不先算每场正确率再平均。原因是一道题就是一次
    判分事实，直接合并全部作答才能避免“题少的会话权重过大”。
    """
    facts = _facts(answers)
    right = sum(1 for answer in facts if answer.is_correct)
    return _rate(right, len(facts))


def sub_avg(answers: Iterable[AnswerFact]) -> float | None:
    """主观题平均分。

    只统计 short_answer（论述）和 scenario（场景）两种题型。多选和代码填空
    即使也有 score，也不能进入主观题均分，否则会把客观题混进画像。
    """
    scores = [
        float(answer.score)
        for answer in _facts(answers)
        if answer.question_type in SUBJECTIVE_QUESTION_TYPES
    ]
    # 没有主观题样本时返回 None，页面据此显示“—”，而不是错误的 0 分。
    if not scores:
        return None
    return round(sum(scores) / len(scores), RATIO_DECIMALS)


def last_active(
    last_video_completed_at: datetime | None,
    answers: Iterable[AnswerFact],
) -> datetime | None:
    """取最近完成视频时间与最近作答时间的较晚者。

    “最近活跃”不是两者相加，也不是优先选作答。只要学生最近学完视频或最近
    完成作答，任一种行为都算活跃，所以取所有候选时间中的最大值。
    """
    answer_times = [answer.answered_at for answer in _facts(answers)]
    candidates = [value for value in (last_video_completed_at, *answer_times) if value is not None]
    return max(candidates) if candidates else None


def profile(student_id: str, snapshot: AnalyticsSnapshot) -> LearningProfile:
    """由学习事实生成画像。

    计数是确定事实：没有购课就是 0 门，没有视频就是 0 个。正确率、主观均分
    和最近活跃时间在无样本时由上面的函数返回 None，二者不能混成同一种“空”。
    """
    return LearningProfile(
        student_id=student_id,
        course_count=max(0, snapshot.course_count),
        completed_video_count=max(0, snapshot.completed_video_count),
        total_video_count=max(0, snapshot.total_video_count),
        overall_accuracy=accuracy(snapshot.answers),
        subjective_avg_score=sub_avg(snapshot.answers),
        last_active_at=last_active(snapshot.last_video_completed_at, snapshot.answers),
    )


def day(value: datetime) -> str:
    """把数据库 UTC 时间转换成中国时区日期。

    数据库统一存 UTC 的无时区时间。例如 UTC 12 月 9 日 16:00，在中国已经是
    12 月 10 日 00:00。因此必须先补上 UTC 时区，再转换成 UTC+8，最后取日期。
    """
    aware = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return aware.astimezone(CHINA_TZ).date().isoformat()


def trend(answers: Iterable[AnswerFact]) -> tuple[MasteryTrendPoint, ...]:
    """按章节 × 中国日期生成掌握度趋势。

    没有 chapter_id 的作答无法决定它属于哪个章节，因此不能猜测归属，直接从
    趋势和薄弱点中排除。分组键同时包含章节和日期，同一章节不同日期会形成
    不同趋势点。
    """
    grouped: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    titles: dict[str, str] = {}
    for answer in _facts(answers):
        if not answer.chapter_id:
            continue
        key = (answer.chapter_id, day(answer.answered_at))
        # [0] 保存答对数，[1] 保存总作答数，最后一次性求正确率。
        grouped[key][0] += int(answer.is_correct)
        grouped[key][1] += 1
        # 第 0 次遇到的标题即可；同一章节 ID 不应出现两个不同业务标题。
        titles.setdefault(answer.chapter_id, answer.chapter_title or answer.chapter_id)

    points = [
        MasteryTrendPoint(
            chapter_id=chapter_id,
            chapter_title=titles[chapter_id],
            date=date,
            accuracy=round(correct / total, RATIO_DECIMALS),
        )
        for (chapter_id, date), (correct, total) in grouped.items()
        if total > 0
    ]
    # 先按日期排序，再按章节 ID 排序，使相同数据每次返回的顺序一致。
    return tuple(sorted(points, key=lambda point: (point.date, point.chapter_id)))


def pct(value: float) -> str:
    """把 0～1 比率转换为百分比文本。

    接口中的 accuracy 使用 0.45 这样的小数；用户需要看到 45%。这里最多保留
    一位小数，并使用 g 格式去掉 45.0% 末尾无意义的 0。
    """
    percentage = round(float(value) * 100, 1)
    return f"{percentage:g}%"


def fallback(chapter_title: str, rate: float) -> str:
    """生成不依赖 LLM 的兜底归因。

    LLM 超时或输出不合规时，仍然要告诉学生应怎样改进。该文案是确定性的，
    因此相同章节和正确率每次都会得到相同结果，便于测试和演示。
    """
    return (
        f"章节「{chapter_title}」正确率 {pct(rate)}，"
        "建议回看对应视频并加强练习"
    )


def weak(answers: Iterable[AnswerFact]) -> tuple[WeakPoint, ...]:
    """筛选薄弱章节并返回最多三个。

    规则要点：
    1. 60% 本身不算薄弱，必须严格小于 0.60；
    2. 先对所有章节做完整聚合，再过滤和排序，不能先截断数据；
    3. 正确率并列时先让样本多的章节靠前，再按 chapter_id 排序，避免接口
       每次返回不同顺序。
    """
    grouped: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    titles: dict[str, str] = {}
    for answer in _facts(answers):
        if not answer.chapter_id:
            continue
        grouped[answer.chapter_id][0] += int(answer.is_correct)
        grouped[answer.chapter_id][1] += 1
        titles.setdefault(answer.chapter_id, answer.chapter_title or answer.chapter_id)

    candidates = []
    for chapter_id, (correct, total) in grouped.items():
        accuracy = round(correct / total, RATIO_DECIMALS) if total else 0.0
        if accuracy < WEAK_POINT_THRESHOLD:
            title = titles[chapter_id]
            candidates.append(
                WeakPoint(
                    chapter_id=chapter_id,
                    chapter_title=title,
                    accuracy=accuracy,
                    reason=fallback(title, accuracy),
                    answer_count=total,
                )
            )

    # 负的答题数用于实现“作答数降序”：数量越大，排序值越小。
    candidates.sort(key=lambda point: (point.accuracy, -point.answer_count, point.chapter_id))
    return tuple(candidates[:WEAK_POINT_LIMIT])


def report(student_id: str, snapshot: AnalyticsSnapshot) -> StudentAnalyticsReport:
    """把三块统计结果组装成学情报告。

    这里只计算，不调用 LLM，也不访问数据库。应用层稍后可只为 weak 中的章节
    补充 AI 归因；归因失败时，每个 WeakPoint 已有的 fallback 文案仍然有效。
    """
    return StudentAnalyticsReport(
        profile=profile(student_id, snapshot),
        trend=trend(snapshot.answers),
        weak_points=weak(snapshot.answers),
    )
