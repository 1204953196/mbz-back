"""学情分析用例：读取事实、执行统计并补全薄弱点解释。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from time import perf_counter

from contexts.learning_analytics.domain.constants import (
    ANALYTICS_VERSION,
    LOW_SAMPLE_COUNT,
)
from contexts.learning_analytics.domain.models import (
    AnalyticsSnapshot,
    StudentAnalyticsReport,
    WeakPoint,
)
from contexts.learning_analytics.domain.ports import (
    AnalyticsProjectionPort,
    WeakPointAttributionPort,
)
from contexts.learning_analytics.domain.statistics import report
from shared.common.exception.base import AppException, NotFoundException
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


def _clean(reason: str | None, fallback: str) -> str:
    """清洗 LLM 返回的一句话归因。

    模型有可能返回空字符串、多个换行或首尾空格，这些内容直接放入卡片会
    造成空白或异常高度。这里把连续空白压成一个空格；如果没有有效内容，
    就使用领域层已经生成的确定性文案。
    """
    text = " ".join(reason.split()) if isinstance(reason, str) else ""
    return text or fallback


class GetAnalytics:
    """获取一个学生的完整学情看板数据。

    store 和 reasoner 都是领域端口，应用层不关心底层是 MySQL、Fake 还是
    DeepSeek。这样单元测试可以完全离线运行，也不会反向依赖其他 context。
    """

    def __init__(
        self,
        store: AnalyticsProjectionPort,
        reasoner: WeakPointAttributionPort,
    ) -> None:
        self.store = store
        self.reasoner = reasoner

    def run(self, student_id: str) -> StudentAnalyticsReport:
        """执行学情分析。

        执行顺序固定为：
        1. 读取学生学习事实；
        2. 用纯函数计算画像、趋势和薄弱点；
        3. 仅当存在薄弱点时请求 LLM 解释；
        4. LLM 失败时保留确定性兜底文案。

        统计发生在调用 LLM 之前。即使 LLM 不可用，画像和趋势也不能受影响。
        """
        started = perf_counter()
        snapshot = self.store.load(student_id)
        loaded = perf_counter()
        if snapshot is None:
            # 学生不存在和“存在但没有学习记录”含义不同：
            # 前者返回 404，后者返回空画像。
            raise NotFoundException("学生不存在")

        result = report(student_id, snapshot)
        if not result.weak_points:
            # 没有薄弱点就没有需要解释的内容，此时完全不调用 LLM。
            self._log(loaded - started, perf_counter() - started, snapshot, result)
            return result

        reasons = self._reasons(result.weak_points)
        explained = tuple(
            replace(point, reason=_clean(reasons.get(point.chapter_id), point.reason))
            for point in result.weak_points
        )
        final = replace(result, weak_points=explained)
        self._log(loaded - started, perf_counter() - started, snapshot, final)
        return final

    @staticmethod
    def _log(
        load_seconds: float,
        total_seconds: float,
        snapshot: AnalyticsSnapshot,
        result: StudentAnalyticsReport,
    ) -> None:
        """记录一条不含个人信息的性能日志。

        日志只包含数据规模和耗时，便于判断瓶颈来自数据库、统计还是 LLM。
        不记录 studentId、章节内容、答案或模型原文，避免日志泄露学生信息。
        """
        logger.info(
            "event=analytics_completed",
            analytics_version=ANALYTICS_VERSION,
            load_ms=round(load_seconds * 1000, 2),
            total_ms=round(total_seconds * 1000, 2),
            answers=len(snapshot.answers),
            trend_points=len(result.trend),
            weak_points=len(result.weak_points),
            low_sample_points=sum(
                point.answer_count < LOW_SAMPLE_COUNT
                for point in result.weak_points
            ),
        )

    def _reasons(self, points: tuple[WeakPoint, ...]) -> Mapping[str, str]:
        """调用归因端口，并把所有失败收敛为兜底。

        学情看板是整页数据。若模型超时或输出异常，只影响“归因建议”这一部分，
        不能让画像和趋势接口整体失败。日志只记录错误类型和薄弱点数量，
        不记录学生 ID、章节来源数据或模型原文。
        """
        try:
            return self.reasoner.attribute(points)
        except (AppException, RuntimeError, ValueError, TimeoutError) as exc:
            logger.warning(
                "event=analytics_attribution_failed",
                error_type=type(exc).__name__,
                weak_points=len(points),
            )
            return {}
