"""学情分析领域端口。

学情模块只读消费练习结果，不引用其他 context 或具体数据库实现。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Protocol

from contexts.learning_analytics.domain.models import AnalyticsSnapshot, WeakPoint


class AnalyticsReadPort(Protocol):
    """读取学生画像事实和已判分作答事实。"""

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """返回快照；学生不存在时返回 None，而不是伪造空数据。"""
        ...


class WeakPointAttributionPort(Protocol):
    """为薄弱点生成一句话归因。"""

    def attribute(self, weak_points: Sequence[WeakPoint]) -> Mapping[str, str]:
        """以 chapterId 为键返回归因；无法生成时返回空映射。"""
        ...
