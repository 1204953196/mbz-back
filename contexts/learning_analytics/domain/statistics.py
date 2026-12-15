"""学情分析的确定性统计规则。

本模块不调用 LLM，不访问数据库，也不依赖其他 context。所有比率使用
答对数 / 已判分作答数计算；日期按中国标准时间 UTC+8 自然日切分。
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from contexts.learning_analytics.domain.constants import (
    FALLBACK_MIN_SAMPLE,
    FALLBACK_RECENT_DROP,
    QUESTION_TYPE_LABELS,
    RATIO_DECIMALS,
    SUBJECTIVE_QUESTION_TYPES,
    TREND_POINT_LIMIT_PER_CHAPTER,
    WEAK_POINT_LIMIT,
    WEAK_POINT_THRESHOLD,
    WEAK_TOPIC_LIMIT,
)
from contexts.learning_analytics.domain.models import (
    AnalyticsSample,
    AnalyticsSnapshot,
    AnswerFact,
    LearningProfile,
    MasteryTrendPoint,
    StudentAnalyticsReport,
    TypeStat,
    WeakPoint,
)
from shared.common.util.date_util import CHINA_TZ


@dataclass(slots=True)
class _Bucket:
    """一个趋势或章节分组的累计值。"""

    right: int = 0
    total: int = 0


@dataclass(slots=True)
class _TypeTally:
    """一个章节中某题型的累计统计。"""

    right: int = 0
    total: int = 0
    score_sum: float = 0.0


@dataclass(slots=True)
class _ChapterTally:
    """一个章节的统考累计和最近作答。"""

    right: int = 0
    total: int = 0
    types: dict[str, _TypeTally] = field(default_factory=dict)
    recent: list[tuple[datetime, bool]] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _Tally:
    """一次遍历得到的全部统计中间结果。

    画像、趋势和薄弱点需要的数据略有不同，但它们都来自同一批作答。把所有
    累加器放在一个对象中，可以在 report() 中只遍历一次作答记录。
    """

    answer_count: int = 0
    right: int = 0
    practice_answers: int = 0
    practice_right: int = 0
    exam_answers: int = 0
    exam_right: int = 0
    sub_total: float = 0.0
    sub_count: int = 0
    last_answer: datetime | None = None
    chapters: dict[str, _ChapterTally] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    #: 知识点 ID -> (模块/课程 ID, 模块名)。看板按模块切换展示趋势与薄弱点，
    #: 趋势点自身不一定带模块信息（旧数据可能缺失），用这张表补齐并兜底。
    modules: dict[str, tuple[str, str]] = field(default_factory=dict)
    days: dict[tuple[str, str, str], _Bucket] = field(default_factory=dict)


def _scan(answers: Iterable[AnswerFact]) -> _Tally:
    """单次遍历并累计所有统计所需数据。

    每次取出作答后同步完成：
    - 总作答数和答对数：用于整体正确率；
    - 主观题分数与数量：用于主观题平均分；
    - 最近作答时间：用于最近活跃时间；
    - 章节累计：用于薄弱点；
    - 章节日期累计：用于掌握度趋势。

    相比各函数分别扫描一遍，本方式把报告统计从最多五次遍历降为一次。
    """
    tally = _Tally()
    for answer in answers:
        tally.answer_count += 1
        tally.right += int(answer.is_correct)
        if answer.session_type == "chapter_exam":
            tally.exam_answers += 1
            tally.exam_right += int(answer.is_correct)
        else:
            tally.practice_answers += 1
            tally.practice_right += int(answer.is_correct)
        tally.last_answer = (
            answer.answered_at
            if tally.last_answer is None
            else max(tally.last_answer, answer.answered_at)
        )

        if answer.question_type in SUBJECTIVE_QUESTION_TYPES:
            tally.sub_total += float(answer.score)
            tally.sub_count += 1

        chapter_id = answer.chapter_id
        if not chapter_id:
            # 无章节作答仍进入整体正确率，但不能猜测它属于哪一章。
            continue
        title = answer.chapter_title or chapter_id
        tally.titles.setdefault(chapter_id, title)

        # 模块归属：同一知识点理论上只属于一门课程，但作答来源可能先缺后补
        # （例如早期记录没有课程信息），所以只在「当前为空且新值非空」时覆盖，
        # 避免第一条的空值把后面的真实模块名顶掉。
        course_id = answer.course_id or ""
        course_title = answer.course_title or ""
        known = tally.modules.get(chapter_id)
        if known is None or (not known[0] and course_id):
            tally.modules[chapter_id] = (course_id, course_title)

        chapter = tally.chapters.setdefault(chapter_id, _ChapterTally())
        chapter.right += int(answer.is_correct)
        chapter.total += 1

        kind = chapter.types.setdefault(
            answer.question_type,
            _TypeTally(),
        )
        kind.right += int(answer.is_correct)
        kind.total += 1
        kind.score_sum += float(answer.score)

        # 只收集答错题的题干主题，供课程相关建议和 LLM 提示词使用。
        # 题干不包含学生答案，经过压缩和截断，避免提示词无界增长。
        if not answer.is_correct and answer.question_text:
            topic = " ".join(answer.question_text.split())[:56]
            if topic and topic not in chapter.topics:
                chapter.topics.append(topic)

        # 只保留最近 5 条作答，用于判断最近走势；列表最多 6 项，空间固定。
        chapter.recent.append((answer.answered_at, answer.is_correct))
        if len(chapter.recent) > 5:
            chapter.recent.sort(key=lambda item: item[0])
            chapter.recent.pop(0)

        key = (course_id, chapter_id, day(answer.answered_at))
        trend = tally.days.setdefault(key, _Bucket())
        trend.right += int(answer.is_correct)
        trend.total += 1
    return tally


def _rate(top: int, bottom: int) -> float | None:
    """计算 0～1 比率。

    没有分母表示没有任何样本。此时不能返回 0，因为 0 的含义是“全部答错”，
    和“尚未作答”完全不同，所以统一返回 None。
    """
    if bottom <= 0:
        return None
    return round(top / bottom, RATIO_DECIMALS)


def _sample(tally: _Tally) -> AnalyticsSample:
    """组装自主练习、章节考试及合计答题样本。"""
    return AnalyticsSample(
        total_answers=tally.answer_count,
        correct_answers=tally.right,
        practice_answers=tally.practice_answers,
        practice_correct=tally.practice_right,
        practice_accuracy=_rate(tally.practice_right, tally.practice_answers),
        exam_answers=tally.exam_answers,
        exam_correct=tally.exam_right,
        exam_accuracy=_rate(tally.exam_right, tally.exam_answers),
    )


def accuracy(answers: Iterable[AnswerFact]) -> float | None:
    """整体正确率 = 答对数 / 已判分作答数。

    这里不按练习场次计算，也不先算每场正确率再平均。原因是一道题就是一次
    判分事实，直接合并全部作答才能避免“题少的会话权重过大”。
    """
    tally = _scan(answers)
    return _rate(tally.right, tally.answer_count)


def sub_avg(answers: Iterable[AnswerFact]) -> float | None:
    """主观题平均分。

    只统计 short_answer（论述）和 scenario（场景）两种题型。多选和代码填空
    即使也有 score，也不能进入主观题均分，否则会把客观题混进画像。
    """
    tally = _scan(answers)
    # 没有主观题样本时返回 None，页面据此显示“—”，而不是错误的 0 分。
    if tally.sub_count == 0:
        return None
    return round(tally.sub_total / tally.sub_count, RATIO_DECIMALS)


def last_active(
    last_video_completed_at: datetime | None,
    answers: Iterable[AnswerFact],
) -> datetime | None:
    """取最近完成视频时间与最近作答时间的较晚者。

    “最近活跃”不是两者相加，也不是优先选作答。只要学生最近学完视频或最近
    完成作答，任一种行为都算活跃，所以取所有候选时间中的最大值。
    """
    tally = _scan(answers)
    candidates = [
        value
        for value in (last_video_completed_at, tally.last_answer)
        if value is not None
    ]
    return max(candidates) if candidates else None


def profile(student_id: str, snapshot: AnalyticsSnapshot) -> LearningProfile:
    """由学习事实生成画像。

    计数是确定事实：没有购课就是 0 门，没有视频就是 0 个。正确率、主观均分
    和最近活跃时间在无样本时由上面的函数返回 None，二者不能混成同一种“空”。
    """
    return _profile(student_id, snapshot, _scan(snapshot.answers))


def _profile(
    student_id: str,
    snapshot: AnalyticsSnapshot,
    tally: _Tally,
) -> LearningProfile:
    """使用已经完成的一次扫描结果构造画像。"""
    return LearningProfile(
        student_id=student_id,
        course_count=max(0, snapshot.course_count),
        completed_video_count=max(0, snapshot.completed_video_count),
        total_video_count=max(0, snapshot.total_video_count),
        overall_accuracy=_rate(tally.right, tally.answer_count),
        subjective_avg_score=(
            round(tally.sub_total / tally.sub_count, RATIO_DECIMALS)
            if tally.sub_count
            else None
        ),
        last_active_at=(
            max(
                value
                for value in (snapshot.last_video_completed_at, tally.last_answer)
                if value is not None
            )
            if snapshot.last_video_completed_at is not None or tally.last_answer is not None
            else None
        ),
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
    return _trend(_scan(answers))


def _trend(tally: _Tally) -> tuple[MasteryTrendPoint, ...]:
    """把一次扫描得到的分组日期累计转换成趋势点。

    分组键是「模块 × 知识点 × 日期」：模块用于前端的切换按钮，知识点决定
    一条曲线。同一知识点跨模块不会出现（课件 ID 全局唯一），把模块放进键里
    只是防御，保证个别脏数据也不会把两门课的同名知识点合并。

    每个知识点只保留最近 ``TREND_POINT_LIMIT_PER_CHAPTER`` 个自然日。学完一整年
    课程的学生会产生上千个「知识点 × 日期」点，全量返回会让折线图和响应体一起
    失控；截断发生在排序之后，保证留下的是最近的日期而不是任意一段。
    """
    points = [
        MasteryTrendPoint(
            chapter_id=chapter_id,
            chapter_title=tally.titles[chapter_id],
            date=date,
            accuracy=round(bucket.right / bucket.total, RATIO_DECIMALS),
            course_id=course_id or tally.modules.get(chapter_id, ("", ""))[0],
            course_title=tally.modules.get(chapter_id, ("", ""))[1],
        )
        for (course_id, chapter_id, date), bucket in tally.days.items()
        if bucket.total > 0
    ]
    # 先按日期排序，再按模块和知识点 ID 排序，使相同数据每次返回的顺序一致。
    points.sort(key=lambda point: (point.date, point.course_id, point.chapter_id))
    series: dict[str, list[MasteryTrendPoint]] = {}
    for point in points:
        series.setdefault(point.chapter_id, []).append(point)
    kept = [
        point
        for chapter_points in series.values()
        for point in chapter_points[-TREND_POINT_LIMIT_PER_CHAPTER:]
    ]
    return tuple(
        sorted(kept, key=lambda point: (point.date, point.course_id, point.chapter_id))
    )


def pct(value: float) -> str:
    """把 0～1 比率转换为百分比文本。

    接口中的 accuracy 使用 0.45 这样的小数；用户需要看到 45%。这里最多保留
    一位小数，并使用 g 格式去掉 45.0% 末尾无意义的 0。
    """
    percentage = round(float(value) * 100, 1)
    return f"{percentage:g}%"


def fallback(
    chapter_title: str,
    rate: float,
    *,
    answer_count: int = 0,
    correct_count: int = 0,
    type_stats: tuple[TypeStat, ...] = (),
    topics: tuple[str, ...] = (),
    recent_accuracy: float | None = None,
    recent_count: int = 0,
) -> str:
    """生成不依赖 LLM 的兜底归因。

    LLM 超时或输出不合规时，仍然要告诉学生具体差在哪、该怎么补。文案按
    数据可得性分四档降级，全部由已算好的确定性统计拼装，相同输入必得相同
    输出，便于测试和演示：

    1. 样本过少（作答数 < ``FALLBACK_MIN_SAMPLE``）：先提示积累数据；
    2. 有题型明细 + 错题主题：最弱题型、具体错题主题、对应动作；
    3. 有题型明细无错题主题：最弱题型、对应动作；
    4. 只有总量：样本量与通用动作。
    """
    head = f"知识点「{chapter_title}」正确率 {pct(rate)}"
    if 0 < answer_count < FALLBACK_MIN_SAMPLE:
        return (
            f"{head}（仅 {answer_count} 题）。样本太少，暂不能判断真实掌握度，"
            "建议先认真、完整地观看本章内容，再做一组练习积累数据。"
        )

    sample = ""
    if answer_count:
        sample = f"（{answer_count} 题答对 {correct_count} 题"
        if (
            recent_count >= FALLBACK_MIN_SAMPLE
            and recent_accuracy is not None
            and recent_accuracy < rate - FALLBACK_RECENT_DROP
        ):
            sample += f"，最近 {recent_count} 题仅 {pct(recent_accuracy)}"
        sample += "）"

    worst = _weakest_type(type_stats)
    if worst is None:
        return f"{head}{sample}。" + _advice(rate, "同类题")

    label = QUESTION_TYPE_LABELS.get(worst.question_type, worst.question_type)
    detail = f"（{pct(worst.accuracy)}，{worst.total} 题对 {worst.right} 题）"
    # topics 目前是「错题题干前 56 字」，不是真正的主题词。把它写进文案会出现
    # “错题涉及 团队需要说明的是…”这种半句话，因此只在接口字段里保留，
    # 不参与兜底文案。
    body = f"{head}{sample}，其中{label}最弱{detail}。"
    return body + _advice(rate, label)


def _weakest_type(stats: tuple[TypeStat, ...]) -> TypeStat | None:
    """取样本不少于 2 题且正确率最低的题型；并列时优先样本多的，再按题型名排序。"""
    eligible = [item for item in stats if item.total >= 2]
    if not eligible:
        return None
    return min(
        eligible,
        key=lambda item: (item.accuracy, -item.total, item.question_type),
    )


def _advice(rate: float, label: str) -> str:
    """按正确率分档给动作，越薄弱动作越靠前。"""
    if rate < 0.30:
        return "建议重看这个知识点的课件，再从基础题开始练起。"
    if rate < 0.50:
        return f"建议先回看该知识点的课件，再完成 2 道{label}复盘。"
    return "建议先做错题复盘，再完成 1 组同知识点练习。"


def weak(answers: Iterable[AnswerFact]) -> tuple[WeakPoint, ...]:
    """筛选薄弱章节并返回最多三个。

    规则要点：
    1. 60% 本身不算薄弱，必须严格小于 0.60；
    2. 先对所有章节做完整聚合，再过滤和排序，不能先截断数据；
    3. 正确率并列时先让样本多的章节靠前，再按 chapter_id 排序，避免接口
       每次返回不同顺序。
    """
    return _weak(_scan(answers))


def _weak(tally: _Tally) -> tuple[WeakPoint, ...]:
    """根据一次扫描得到的章节累计筛选薄弱点。

    门槛用未取整的原始比率比较，避免 59.995% 被四舍五入成 60% 后漏判；
    对外展示的 accuracy 才按 RATIO_DECIMALS 取整。
    """
    candidates = []
    for chapter_id, bucket in tally.chapters.items():
        if bucket.total == 0 or bucket.right / bucket.total >= WEAK_POINT_THRESHOLD:
            continue
        title = tally.titles[chapter_id]
        course_id, course_title = tally.modules.get(chapter_id, ("", ""))
        accuracy = round(bucket.right / bucket.total, RATIO_DECIMALS)
        stats = tuple(
            TypeStat(
                question_type=kind,
                right=value.right,
                total=value.total,
                score_sum=value.score_sum,
                accuracy=(
                    round(value.right / value.total, RATIO_DECIMALS)
                    if value.total
                    else 0.0
                ),
                average_score=(
                    round(value.score_sum / value.total, RATIO_DECIMALS)
                    if value.total
                    else 0.0
                ),
            )
            for kind, value in sorted(bucket.types.items())
        )
        recent = sorted(bucket.recent, key=lambda item: item[0])
        recent_count = len(recent)
        recent_accuracy = (
            round(
                sum(int(is_correct) for _, is_correct in recent) / recent_count,
                RATIO_DECIMALS,
            )
            if recent_count
            else None
        )
        candidates.append(
            WeakPoint(
                chapter_id=chapter_id,
                chapter_title=title,
                accuracy=accuracy,
                course_id=course_id,
                course_title=course_title,
                # 兜底文案按数据可得性分四档，只用这里已算好的统计拼装；
                # 题型明细与错题主题同时进入接口的 typeStats/topics 字段。
                reason=fallback(
                    title,
                    accuracy,
                    answer_count=bucket.total,
                    correct_count=bucket.right,
                    type_stats=stats,
                    topics=tuple(bucket.topics[:WEAK_TOPIC_LIMIT]),
                    recent_accuracy=recent_accuracy,
                    recent_count=recent_count,
                ),
                answer_count=bucket.total,
                correct_count=bucket.right,
                type_stats=stats,
                recent_accuracy=recent_accuracy,
                recent_count=recent_count,
                topics=tuple(bucket.topics[:WEAK_TOPIC_LIMIT]),
            )
        )

    # 负的答题数用于实现“作答数降序”：数量越大，排序值越小。
    candidates.sort(key=lambda point: (point.accuracy, -point.answer_count, point.chapter_id))

    # 按课程分组各取前 WEAK_POINT_LIMIT，而不是全局只取前三个：看板按模块
    # 切换展示，全局截断会让某门课的薄弱点排不进总榜前 3，切到该模块时右侧
    # 空白，还误显示「没有薄弱点」的表扬空态。分组后每门课都保有自己的薄弱点。
    per_course: dict[str, list[WeakPoint]] = {}
    for point in candidates:
        per_course.setdefault(point.course_id, []).append(point)
    grouped = sorted(per_course.values(), key=lambda group: group[0].accuracy)
    selected: list[WeakPoint] = []
    for group in grouped:
        selected.extend(group[:WEAK_POINT_LIMIT])
    return tuple(selected)


def report(student_id: str, snapshot: AnalyticsSnapshot) -> StudentAnalyticsReport:
    """把三块统计结果组装成学情报告。

    这里只计算，不调用 LLM，也不访问数据库。应用层稍后可只为 weak 中的章节
    补充 AI 归因；归因失败时，每个 WeakPoint 已有的 fallback 文案仍然有效。
    """
    tally = _scan(snapshot.answers)
    return StudentAnalyticsReport(
        profile=_profile(student_id, snapshot, tally),
        sample=_sample(tally),
        trend=_trend(tally),
        weak_points=_weak(tally),
    )
