"""通过共享 LLMPort 生成薄弱点归因。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from contexts.learning_analytics.domain.models import WeakPoint
from contexts.learning_analytics.infrastructure.cache import ReasonCache
from shared.common.exception.base import AppException
from shared.common.util.json_util import try_parse_json
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

_PROMPT = """
你是学习分析助手。根据给定章节的统计事实和错题主题，为每个章节生成一句具体、
友善、有先后顺序的改进建议。必须引用至少一个具体题型事实；如果提供了 topics，
还必须点名至少一个错题主题或核心概念。建议必须对应课程内容，不能只套用通用话术。
给出两个与这些主题直接相关的可执行动作。
不能改变正确率，不能编造学生没有做过的行为，不要使用空泛的“多加练习”，
不要提及价格、排名或其他学生。只输出 JSON：
{"items":[{"chapterId":"章节ID","reason":"一句话建议"}]}
""".strip()

_MAX_REASON = 240
_PERCENT = re.compile(r"\d+(?:\.\d+)?%")
_BLOCKED = re.compile(r"https?://|www\.|价格|收费|学费|排名|手机号|微信号")
_CONCRETE = re.compile(r"多选题|论述题|场景题|代码填空|最近")


def _clean(reason: object, point: WeakPoint) -> str | None:
    """清洗并校验模型建议。

    只接受不长的单行文本：
    - 连续空白压缩成一个空格；
    - 最多保留第一句话；
    - 超过 160 字直接拒绝；
    - 拒绝链接、价格、排名和联系方式；
    - 如果出现百分比，必须与当前章节正确率一致，防止模型改写事实。
    """
    if not isinstance(reason, str):
        return None
    text = " ".join(reason.split())
    if (
        not text
        or len(text) > _MAX_REASON
        or _BLOCKED.search(text)
        or (
            _CONCRETE.search(text) is None
            and not any(topic[:12] in text for topic in point.topics)
        )
    ):
        return None

    for mark in ("。", "！", "？", "!", "?"):
        index = text.find(mark)
        if index >= 0:
            text = text[: index + 1]
            break

    expected = f"{round(point.accuracy * 100, 1):g}%"
    if any(value != expected for value in _PERCENT.findall(text)):
        return None
    return text


class LLMAttribution:
    """实现 WeakPointAttributionPort 的 LLM 适配器。

    学情看板需要快速返回整页数据，因此该适配器只在当前请求调用一次模型，
    不进行重试。调用失败或输出不合法时返回空映射，应用层会自动使用
    domain 中已经生成的确定性兜底文案。
    """

    def __init__(self, llm: LLMPort, cache: ReasonCache | None = None) -> None:
        self.llm = llm
        self.cache = cache or ReasonCache()

    def attribute(self, points: Sequence[WeakPoint]) -> Mapping[str, str]:
        """生成 chapterId 到一句话建议的映射。

        传给模型的有章节统计和截断后的错题主题，不包含学生姓名、手机号、
        学生 ID、选项或学生答案，避免把个人信息发送给外部模型。

        相同章节统计命中缓存时直接复用建议；只对未命中项调用一次模型，
        从而同时降低接口延迟和全组共享的模型调用量。
        """
        if not points:
            # 没有薄弱点就不调用模型，减少等待和费用。
            return {}

        reasons: dict[str, str] = {}
        missing: list[WeakPoint] = []
        for point in points:
            cached = self.cache.get(self._key(point))
            if cached is None:
                missing.append(point)
            else:
                reasons[point.chapter_id] = cached
        if not missing:
            return reasons

        payload = [
            {
                "chapterId": point.chapter_id,
                "chapterTitle": point.chapter_title,
                "accuracy": point.accuracy,
                "answerCount": point.answer_count,
                "recentAccuracy": point.recent_accuracy,
                "recentCount": point.recent_count,
                "topics": list(point.topics),
                "types": [
                    {
                        "type": item.question_type,
                        "right": item.right,
                        "total": item.total,
                        "avgScore": round(item.score_sum / item.total, 4)
                        if item.total
                        else 0.0,
                    }
                    for item in point.type_stats
                ],
            }
            for point in missing
        ]
        messages = [
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": str(payload)},
        ]
        try:
            result = self.llm.chat(
                messages,
                temperature=0.5,
                max_tokens=400,
                response_format="json_object",
            )
        except (AppException, OSError, TimeoutError, ValueError) as exc:
            logger.warning(
                "event=analytics_attribution_failed",
                error_type=type(exc).__name__,
                weak_points=len(missing),
            )
            return reasons

        data = try_parse_json(result.content)
        items = data.get("items") if isinstance(data, dict) else None
        if not isinstance(items, list):
            logger.warning(
                "event=analytics_attribution_failed",
                error_type="invalid_output",
                weak_points=len(missing),
            )
            return reasons

        wanted = {point.chapter_id: point for point in missing}
        for item in items:
            if not isinstance(item, dict):
                continue
            chapter_id = item.get("chapterId")
            point = wanted.get(chapter_id)
            if point is None:
                continue
            text = _clean(item.get("reason"), point)
            if text is not None:
                reasons[chapter_id] = text
                self.cache.put(self._key(point), text)
        return reasons

    @staticmethod
    def _key(point: WeakPoint) -> str:
        """构造不含学生身份的缓存键。

        正确率保存四位小数，作答数保留原值，能避免不同统计样本误用建议。
        """
        topics = "|".join(point.topics)
        types = ",".join(
            f"{item.question_type}:{item.right}/{item.total}/{item.score_sum:.2f}"
            for item in point.type_stats
        )
        return (
            f"{point.chapter_id}|{point.chapter_title}|"
            f"{point.accuracy:.4f}|{point.answer_count}|"
            f"{point.recent_accuracy}|{point.recent_count}|{topics}|{types}"
        )
