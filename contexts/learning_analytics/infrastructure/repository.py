"""学情投影仓储。

该仓储不再直接拼装上游统计查询。它只订阅学情领域事件，并把消费者生成的
投影交给 application，从而把上游数据访问隔离在 EventSource 适配器中。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from contexts.learning_analytics.application.project import ReadProjection
from contexts.learning_analytics.domain.models import AnalyticsSnapshot
from contexts.learning_analytics.infrastructure.event_source import EventSource


class AnalyticsRepo:
    """面向 application 的投影仓储。

    AnalyticsRepo 只负责把“事件订阅”和“投影读取”组装起来。真正的上游访问
    藏在 AnalyticsEventPort 的实现中，接口层看不到数据库查询。
    """

    def __init__(self, session: Session) -> None:
        self.source = EventSource(session)

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """订阅事件后返回学生投影。"""
        return ReadProjection(self.source).load(student_id)
