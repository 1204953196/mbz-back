"""analytics 域契约：GET /api/v1/analytics/student/{studentId}（组员4 实现）。"""

from __future__ import annotations

from api.contracts.common import ContractModel


class StudentProfile(ContractModel):
    """学生画像。"""

    student_id: str
    course_count: int = 0
    completed_video_count: int = 0
    total_video_count: int = 0
    overall_accuracy: float | None = None
    subjective_avg_score: float | None = None
    last_active_at: str | None = None


class MasteryTrendPoint(ContractModel):
    """掌握度趋势点。

    ``courseId`` / ``courseTitle`` 是模块归属，前端据此把趋势点分组到模块
    切换按钮下。两者都可能为空串（早期数据或未归属作答），前端需按「未归属」
    分组兜底，不能假设一定非空。
    """

    chapter_id: str
    chapter_title: str
    date: str
    accuracy: float
    course_id: str = ""
    course_title: str = ""


class AnalyticsSample(ContractModel):
    """答题样本概况，区分自主练习和章节考试。"""

    total_answers: int = 0
    correct_answers: int = 0
    practice_answers: int = 0
    practice_correct: int = 0
    practice_accuracy: float | None = None
    exam_answers: int = 0
    exam_correct: int = 0
    exam_accuracy: float | None = None


class TypeStat(ContractModel):
    """薄弱章节中的题型统计。"""

    question_type: str
    right: int
    total: int
    accuracy: float
    average_score: float


class WeakPoint(ContractModel):
    """薄弱点。

    ``courseId`` 用于让薄弱点卡片跟随「模块切换按钮」一起过滤，和趋势图
    保持同一模块，避免出现「图上是 A 课、卡片是 B 课」的错位。
    """

    chapter_id: str
    chapter_title: str
    accuracy: float
    reason: str
    course_id: str = ""
    course_title: str = ""
    answer_count: int = 0
    correct_count: int = 0
    recent_accuracy: float | None = None
    recent_count: int = 0
    topics: list[str] = []
    type_stats: list[TypeStat] = []


class AnalyticsBoardResponse(ContractModel):
    """学情看板响应。"""

    profile: StudentProfile
    sample: AnalyticsSample = AnalyticsSample()
    trend: list[MasteryTrendPoint] = []
    weak_points: list[WeakPoint] = []
