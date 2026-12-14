"""领域报告与冻结 API 契约之间的转换。"""

from __future__ import annotations

from api.contracts.analytics import (
    AnalyticsBoardResponse,
    AnalyticsSample,
    MasteryTrendPoint,
    StudentProfile,
    TypeStat,
)
from api.contracts.analytics import WeakPoint as WeakPointDTO
from contexts.learning_analytics.domain.models import StudentAnalyticsReport
from shared.common.util.date_util import to_iso
from shared.infrastructure.web.response import ApiResponse


class AnalyticsEnvelope(ApiResponse):
    """学情接口的统一外层响应。"""

    data: AnalyticsBoardResponse


def to_dto(result: StudentAnalyticsReport) -> AnalyticsBoardResponse:
    """把领域模型转换成 api/contracts 中冻结的 camelCase DTO。

    领域层使用 Python 的 snake_case 和 tuple；接口层负责时间格式、列表外形
    和字段名转换。页面只依赖 api/contracts，不直接接触领域 dataclass。
    """
    source = result.profile
    return AnalyticsBoardResponse(
        profile=StudentProfile(
            student_id=source.student_id,
            course_count=source.course_count,
            completed_video_count=source.completed_video_count,
            total_video_count=source.total_video_count,
            overall_accuracy=source.overall_accuracy,
            subjective_avg_score=source.subjective_avg_score,
            last_active_at=to_iso(source.last_active_at),
        ),
        sample=AnalyticsSample(
            total_answers=result.sample.total_answers,
            correct_answers=result.sample.correct_answers,
            practice_answers=result.sample.practice_answers,
            practice_correct=result.sample.practice_correct,
            practice_accuracy=result.sample.practice_accuracy,
            exam_answers=result.sample.exam_answers,
            exam_correct=result.sample.exam_correct,
            exam_accuracy=result.sample.exam_accuracy,
        ),
        trend=[
            MasteryTrendPoint(
                chapter_id=point.chapter_id,
                chapter_title=point.chapter_title,
                date=point.date,
                accuracy=point.accuracy,
            )
            for point in result.trend
        ],
        weak_points=[
            WeakPointDTO(
                chapter_id=point.chapter_id,
                chapter_title=point.chapter_title,
                accuracy=point.accuracy,
                reason=point.reason,
                answer_count=point.answer_count,
                correct_count=point.correct_count,
                recent_accuracy=point.recent_accuracy,
                recent_count=point.recent_count,
                topics=list(point.topics),
                type_stats=[
                    TypeStat(
                        question_type=item.question_type,
                        right=item.right,
                        total=item.total,
                        accuracy=(
                            round(item.right / item.total, 4)
                            if item.total
                            else 0.0
                        ),
                        average_score=(
                            round(item.score_sum / item.total, 4)
                            if item.total
                            else 0.0
                        ),
                    )
                    for item in point.type_stats
                ],
            )
            for point in result.weak_points
        ],
    )
