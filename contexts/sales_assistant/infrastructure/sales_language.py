"""通过共享 LLMPort 解释意图，并用当前查询到的课程生成可核对的推荐话术。"""

import json
import re

from contexts.sales_assistant.application.chat import Interpretation
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.domain.recommendation import CourseSummary, build_recommendation_reply
from shared.infrastructure.llm.port import LLMPort, request_json


def undecided_direction(message: str) -> bool:
    return bool(re.search(
        r"没想好|拿不定|还是不确定|(?:不知道|不确定|不清楚)(?:该|要|应该)?(?:学|选|选学)(?:哪个|什么|哪种)?"
        r"|(?:没|未)(?:有)?(?:决定|确定)(?:要|该)?(?:学|选|做|方向|岗位)"
        r"|(?:不要|别|不用)(?:帮我|替我|给我)(?:选|定)(?:具体|目标)?(?:岗位|方向)",
        message,
    ))


class SalesLanguage:
    def __init__(self, llm: LLMPort) -> None:
        self._llm = llm

    def classify(self, message: str, state: dict) -> Interpretation:
        intents = "、".join(SalesIntent)
        prompt = (
            f"识别本轮售前意图，从 {intents} 中选一个。"
            "比较岗位或选择方向用 direction_guide。问具体课程讲什么用 course_intro。"
            "报到、合同、发票和就业支持用 enrollment_faq。录播与辅导、轮班排课、作业和学习周期用 study_faq。"
            "仅当用户明确同意登记联系方式时用 lead_capture。提到联系老师也可能只是在询问服务。"
            "结合上轮状态理解追问，以本轮问题为准。"
            "输出 JSON，intent 为意图。uncertain 表示用户拿不定方向，compareDirections 表示本轮只想比较方向。"
        )
        content = json.dumps({"message": message, "previousState": state}, ensure_ascii=False)
        result = request_json(self._llm, [
            {"role": "system", "content": prompt},
            {"role": "user", "content": content},
        ], temperature=0.0, response_format="json_object", required_keys=["intent"])
        uncertain = undecided_direction(message)
        comparing = bool(re.search(
            r"(?:比较|对比|区别|选哪个).{0,12}(?:方向|岗位)|(?:方向|岗位).{0,12}区别"
            r"|(?:两个|几个|不同).{0,8}(?:方向|岗位).{0,12}怎么选", message,
        ))
        if result:
            try:
                is_uncertain = result.get("uncertain", uncertain) is True
                compare_directions = result.get("compareDirections", comparing) is True
                return Interpretation(SalesIntent(result["intent"]), is_uncertain, compare_directions)
            except ValueError:
                pass
        return Interpretation(SalesIntent.DIRECTION_GUIDE, uncertain, comparing)

    def recommend(self, courses: list[CourseSummary]) -> str:
        if not courses:
            return build_recommendation_reply([])
        sentences = [build_recommendation_reply([course]) for course in courses]
        prompt = (
            "从本轮真实课程的候选介绍中选一至两条，可调整顺序，逐字拼成回复。"
            "使用简明、专业的咨询用语，直接说明课程内容，不添加来源、引述或宣传语。"
            "只介绍课程名与核心内容，不报价格或课时、不假设学习路径、不承诺就业。"
            '只输出 JSON，格式为 {"reply":"候选介绍"}。'
        )
        result = request_json(self._llm, [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(sentences, ensure_ascii=False)},
        ], temperature=0.6, response_format="json_object", required_keys=["reply"])
        reply = result.get("reply") if result else None
        if isinstance(reply, str):
            reply = reply.strip()
            for first in sentences:
                if reply.startswith(first):
                    rest = reply[len(first):].strip()
                    if not rest or (rest != first and rest in sentences):
                        return reply
        return build_recommendation_reply(courses)
