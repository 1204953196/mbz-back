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
    """掌握度趋势点。"""

    chapter_id: str
    chapter_title: str
    date: str
    accuracy: float


class WeakPoint(ContractModel):
    """薄弱点。"""

    chapter_id: str
    chapter_title: str
    accuracy: float
    reason: str


class AnalyticsBoardResponse(ContractModel):
    """学情看板响应。"""

    profile: StudentProfile
    trend: list[MasteryTrendPoint] = []
    weak_points: list[WeakPoint] = []
