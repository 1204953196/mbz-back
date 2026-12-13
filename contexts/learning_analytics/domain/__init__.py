"""learning_analytics · domain 层 —— 实体、值对象、业务规则、端口定义（零框架依赖）。"""

from __future__ import annotations

from contexts.learning_analytics.domain.events import (
    AnalyticsEvent,
    AnswerGraded,
    CourseEnrolled,
    StudentSeen,
    TutoringAnswered,
    TutoringAsked,
    VideoAvailable,
    VideoCompleted,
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
from contexts.learning_analytics.domain.statistics import (
    accuracy,
    fallback,
    last_active,
    profile,
    report,
    sub_avg,
    trend,
    weak,
)

__all__ = [
    "AnalyticsEvent",
    "AnalyticsSample",
    "AnalyticsSnapshot",
    "AnswerGraded",
    "AnswerFact",
    "CourseEnrolled",
    "LearningProfile",
    "MasteryTrendPoint",
    "StudentAnalyticsReport",
    "StudentSeen",
    "TutoringAnswered",
    "TutoringAsked",
    "TypeStat",
    "VideoAvailable",
    "VideoCompleted",
    "WeakPoint",
    "accuracy",
    "fallback",
    "last_active",
    "profile",
    "report",
    "sub_avg",
    "trend",
    "weak",
]
