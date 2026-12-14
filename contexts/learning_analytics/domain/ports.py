"""学情分析领域端口。

学情模块只消费自己的领域事件和投影，不引用其他 context 模型，也不让
application 或 interface 直接依赖数据库。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Protocol

from contexts.learning_analytics.domain.events import AnalyticsEvent
from contexts.learning_analytics.domain.models import (
    AnalyticsSnapshot,
    CourseCatalog,
    WeakPoint,
)


class AnalyticsEventPort(Protocol):
    """订阅某个学生的练习、批改和答疑事件。"""

    def subscribe(self, student_id: str) -> Iterable[AnalyticsEvent]:
        """返回该学生的事件流；没有学生事实时返回空流。"""
        ...


class CourseCatalogPort(Protocol):
    """读取学生在课程平台上真实的已购课程与课件。

    学情看板不能依赖本地缓存表来回答"买了几门课、有多少课件"：真实部署里
    这些缓存表没有写入方。实现负责向上游发起只读请求，并且只返回展示与统计
    所需的字段。

    约定：
    - 凭证失效必须抛出项目语义的未授权异常，由接口层返回 401；
    - 其余失败由调用方降级为本地缓存，不能让整页学情失败；
    - 返回空目录表示"确实没有已购课程"，不是读取失败。
    """

    def load(self, student_id: str) -> CourseCatalog:
        """返回该学生的课程目录。"""
        ...


class AnalyticsProjectionPort(Protocol):
    """读取事件消费者生成的学生学情投影。"""

    def load(self, student_id: str) -> AnalyticsSnapshot | None:
        """返回投影快照。

        学生尚未同步到本地（课程平台已登录、本地还没有事实）时返回 None，
        由应用层按空画像处理：计数为 0、比率为 null，不返回 404。None 只表示
        "没有可判定的事实"，不能用来伪造任何统计值。
        """
        ...


class WeakPointAttributionPort(Protocol):
    """为薄弱点生成一句话归因。"""

    def attribute(self, weak_points: Sequence[WeakPoint]) -> Mapping[str, str]:
        """以 chapterId 为键返回归因；无法生成时返回空映射。"""
        ...
