"""学情分析领域模型。

领域模型只描述统计所需的作答事实和计算结果，不引用 ORM 或 API schema。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True, slots=True)
class AnswerFact:
    """一条已提交且已判分的作答事实。"""

    question_type: str
    is_correct: bool
    score: float
    answered_at: datetime
    chapter_id: str | None = None
    chapter_title: str | None = None
    question_text: str | None = None
    session_type: str = "practice"


@dataclass(frozen=True, slots=True)
class AnalyticsSnapshot:
    """生成学情报告所需的学生学习事实。"""

    course_count: int = 0
    completed_video_count: int = 0
    total_video_count: int = 0
    last_video_completed_at: datetime | None = None
    answers: tuple[AnswerFact, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class CatalogCourse:
    """课程平台上一个真实的已购课程。"""

    course_id: str
    title: str = ""


@dataclass(frozen=True, slots=True)
class CatalogVideo:
    """课程平台上一个真实课件及其章节归属。

    上游只给 chapterId，不给章节名；`chapter_title` 可能是适配器按顺序推导出的
    「第 N 章」，因此它只是展示用文案，不能当作上游原始字段。
    """

    video_id: str
    course_id: str
    chapter_id: str | None = None
    chapter_title: str | None = None


@dataclass(frozen=True, slots=True)
class CourseCatalog:
    """一次读取得到的已购课程与课件清单。空元组表示确实没有已购课程。"""

    courses: tuple[CatalogCourse, ...] = field(default_factory=tuple)
    videos: tuple[CatalogVideo, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class LearningProfile:
    """学习画像计算结果。"""

    student_id: str
    course_count: int
    completed_video_count: int
    total_video_count: int
    overall_accuracy: float | None
    subjective_avg_score: float | None
    last_active_at: datetime | None


@dataclass(frozen=True, slots=True)
class AnalyticsSample:
    """画板上方使用的答题样本概况。"""

    total_answers: int = 0
    correct_answers: int = 0
    practice_answers: int = 0
    practice_correct: int = 0
    practice_accuracy: float | None = None
    exam_answers: int = 0
    exam_correct: int = 0
    exam_accuracy: float | None = None


@dataclass(frozen=True, slots=True)
class MasteryTrendPoint:
    """章节在某个中国时区自然日的掌握度。"""

    chapter_id: str
    chapter_title: str
    date: str
    accuracy: float


@dataclass(frozen=True, slots=True)
class TypeStat:
    """一个章节中某题型的确定性统计。

    正确率与平均分在这里一次算好，接口层只做字段转名，不再重复实现统计口径。
    """

    question_type: str
    right: int
    total: int
    score_sum: float
    accuracy: float
    average_score: float


@dataclass(frozen=True, slots=True)
class WeakPoint:
    """薄弱点及其确定性兜底说明。"""

    chapter_id: str
    chapter_title: str
    accuracy: float
    reason: str
    answer_count: int = 0
    correct_count: int = 0
    type_stats: tuple[TypeStat, ...] = field(default_factory=tuple)
    recent_accuracy: float | None = None
    recent_count: int = 0
    topics: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True, slots=True)
class StudentAnalyticsReport:
    """学情看板的三块领域结果。"""

    profile: LearningProfile
    sample: AnalyticsSample = field(default_factory=AnalyticsSample)
    trend: tuple[MasteryTrendPoint, ...] = field(default_factory=tuple)
    weak_points: tuple[WeakPoint, ...] = field(default_factory=tuple)
