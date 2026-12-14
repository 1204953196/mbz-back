"""学情分析领域端口。

学情模块只消费自己的领域事件和投影，不引用其他 context 模型，也不让
application 或 interface 直接依赖数据库。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

from contexts.learning_analytics.domain.events import AnalyticsEvent
from contexts.learning_analytics.domain.models import AnalyticsSnapshot, WeakPoint


class AnalyticsEventPort(Protocol):
    """订阅某个学生的练习、批改和答疑事件。"""

    def subscribe(self, student_id: str) -> Iterable[AnalyticsEvent]:
        """返回该学生的事件流；没有学生事实时返回空流。"""
        ...


class AnalyticsProjectionPort(Protocol):
    """读取事件消费者生成的学生学情投影。"""

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """返回投影快照；学生不存在时返回 None，而不是伪造空数据。"""
        ...


class WeakPointAttributionPort(Protocol):
    """为薄弱点生成一句话归因。"""

    def attribute(self, weak_points: Sequence[WeakPoint]) -> Mapping[str, str]:
        """以 chapterId 为键返回归因；无法生成时返回空映射。"""
        ...
