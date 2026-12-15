"""通过共享 LLMPort 生成薄弱点归因。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor

from contexts.learning_analytics.domain.constants import QUESTION_TYPE_LABELS
from contexts.learning_analytics.domain.models import TypeStat, WeakPoint
from contexts.learning_analytics.infrastructure.cache import ReasonCache
from shared.common.util.json_util import safe_dumps
from shared.infrastructure.llm.port import LLMPort, request_json
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

_PROMPT = """
你是学习分析助手。根据给定知识点（课件）的统计事实和错题主题，为每个知识点生成
一句具体、友善、有先后顺序的改进建议。必须引用至少一个具体题型事实；如果提供了
topics，还必须点名至少一个错题主题或核心概念。建议必须对应课程内容，不能只套用
通用话术。给出两个与这些主题直接相关的可执行动作，整句不超过 60 个字。
有 types 时请原样引用其中一项有错题的 fact 作为开头，用逗号接具体建议，不另算百分比。
不能改变正确率，不能编造学生没有做过的行为，不要使用空泛的“多加练习”，
不要提及价格、排名或其他学生。只输出 JSON，不要任何解释文字：
{"items":[{"chapterId":"知识点ID","reason":"一句话建议"}]}
""".strip()

#: 单条建议最多保留的字符数，比提示词要求的 60 字留出余量。
_MAX_REASON = 160

#: 单次归因的输出预算。3 个薄弱点 × 60 字中文 + JSON 结构，400 tokens 会被截断。
_MAX_TOKENS = 1200

#: 归因等待预算。学情看板是整页数据，模型慢于该预算就立刻回落确定性文案，
#: 不能把整页拖住。归因使用的是关闭思考的模型实例（见 interface/dependencies.py），
#: 实测平均 1 秒内返回，4 秒已是三倍余量。
_TIMEOUT_SECONDS = 4.0

#: 归因调用放到独立线程池，模型 hang 住时不占用请求线程。
_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="analytics-attribution")

_PERCENT = re.compile(r"\d+(?:\.\d+)?%")
_BLOCKED = re.compile(r"https?://|www\.|价格|收费|学费|排名|手机号|微信号")
_CONCRETE = re.compile(r"多选题|论述题|场景题|代码填空|最近")
_TYPE_COUNT = re.compile(r"(?:" + "|".join(QUESTION_TYPE_LABELS.values()) + r")(?:答对)?\d+/\d+")


def _type_fact(item: TypeStat) -> str:
    label = QUESTION_TYPE_LABELS.get(item.question_type, item.question_type)
    return f"{label}答对{item.right}/{item.total}"


def _percent(value: float) -> str:
    """把 0～1 比率转成与统计口径一致的百分比文本。"""
    return f"{round(float(value) * 100, 1):g}%"


def _allowed_percents(point: WeakPoint) -> set[str]:
    """模型允许引用的百分比集合。

    章节正确率、最近若干题正确率和分题型正确率都是提示词里已经给出的事实，
    引用它们不算改写数据；其他百分比一律视为编造。
    """
    allowed = {_percent(point.accuracy)}
    if point.recent_accuracy is not None:
        allowed.add(_percent(point.recent_accuracy))
    allowed.update(_percent(item.accuracy) for item in point.type_stats if item.total)
    return allowed


def _clean(reason: object, point: WeakPoint) -> str | None:
    """清洗并校验模型建议。

    只接受不长的单行文本：
    - 连续空白压缩成一个空格；
    - 超过 160 字直接拒绝；
    - 拒绝链接、价格、排名和联系方式；
    - 必须引用题型事实或错题主题，避免空泛套话；
    - 截断到第一句话；
    - 出现的百分比必须是提示词里给出过的统计值，防止模型改写事实。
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

    allowed = _allowed_percents(point)
    if any(value not in allowed for value in _PERCENT.findall(text)):
        return None
    facts = {_type_fact(item).replace("答对", "") for item in point.type_stats}
    for count in _TYPE_COUNT.findall(text.replace(" ", "")):
        if count.replace("答对", "") not in facts:
            return None
    return text


class LLMAttribution:
    """实现 WeakPointAttributionPort 的 LLM 适配器。

    归因是学情看板的增强项，不是必需项：
    - 输出解析失败由 ``request_json`` 重试一次并记 ``event=llm_parse_failed``；
    - 超过等待预算、模型报错或输出不合规，一律返回空映射，
      应用层与领域层已有的确定性文案继续生效，画像和趋势不受影响。
    """

    def __init__(
        self,
        llm: LLMPort,
        cache: ReasonCache | None = None,
        *,
        timeout: float = _TIMEOUT_SECONDS,
    ) -> None:
        self.llm = llm
        self.cache = cache or ReasonCache()
        self.timeout = timeout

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

        try:
            data = _EXECUTOR.submit(self._ask, list(missing)).result(timeout=self.timeout)
        except TimeoutError:
            logger.warning(
                "event=analytics_attribution_failed",
                error_type="timeout",
                timeout_seconds=self.timeout,
                weak_points=len(missing),
            )
            return reasons
        except Exception as exc:  # 归因失败不能影响整页看板
            logger.warning(
                "event=analytics_attribution_failed",
                error_type=type(exc).__name__,
                weak_points=len(missing),
            )
            return reasons
        if data is None:
            return reasons

        items = data.get("items")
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

    def _ask(self, points: Sequence[WeakPoint]) -> dict | None:
        """在线程池中完成一次带重试的结构化请求。"""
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
                        "fact": _type_fact(item),
                        "right": item.right,
                        "total": item.total,
                        "accuracy": item.accuracy,
                        "avgScore": item.average_score,
                    }
                    for item in point.type_stats
                ],
            }
            for point in points
        ]
        messages = [
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": safe_dumps(payload) or str(payload)},
        ]
        return request_json(
            self.llm,
            messages,
            temperature=0.5,
            max_tokens=_MAX_TOKENS,
            response_format="json_object",
            required_keys=["items"],
        )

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
