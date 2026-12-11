"""独立营销助手的意图判断。知识标题和客户问法取自同一份已核实的售前资料。"""

import json
import re
import unicodedata
from collections.abc import Sequence
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path

from contexts.sales_assistant.application.chat import Interpretation
from contexts.sales_assistant.domain.contacts import has_capture_request
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.domain.recommendation import CourseSummary, build_recommendation_reply
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage, undecided_direction
from shared.common.exception.base import InternalErrorException, LLMUnavailableException
from shared.infrastructure.llm.port import LLMPort, request_json

_DATA = Path(__file__).resolve().parents[3] / "data"
UNSUPPORTED = "暂不支持回答此类问题。"
_ACTIONS = {"guide", "courses", "unsupported", "consent", "catalog"}


def normalize(question: str) -> str:
    text = unicodedata.normalize("NFKC", question).casefold()
    text = re.sub(r"^(?:你好|您好)?(?:请问一下|请问|我想问一下|我想问问)", "", text)
    return re.sub(r"[\W_]+", "", text)


class QuestionBank:
    def __init__(self, titles: list[str], aliases: dict[str, list[str]]) -> None:
        self.titles = set(titles)
        if set(aliases) - self.titles - _ACTIONS:
            raise ValueError("客户问法关联了不存在的 FAQ 标题")
        self.options = {normalize(title): title for title in titles}
        for title, questions in aliases.items():
            for question in questions:
                key = normalize(question)
                if self.options.setdefault(key, title) != title:
                    raise ValueError(f"问法关联了多种答复：{question}")

    def match(self, message: str) -> str | None:
        key = normalize(message)
        if key in self.options:
            return self.options[key]
        # Strip conversational wrappers without dropping topic words or conditions.
        key = re.sub(r"^(?:我想了解一下|我想了解|我想知道|能告诉我|麻烦问一下|请问下)", "", key)
        if key in self.options:
            return self.options[key]
        # 只接受轻微改写。较长提问新加的条件、否定或第二个问题可能改变答案。
        if not 5 <= len(key) <= 64:
            return None
        ranks = {}
        for example, title in self.options.items():
            if title in _ACTIONS or abs(len(key) - len(example)) > 4:
                continue
            score = SequenceMatcher(None, key, example, autojunk=False).ratio()
            if score >= 0.89:
                ranks[title] = max(ranks.get(title, 0), score)
        best = sorted(ranks, key=ranks.get, reverse=True)
        if best and (len(best) == 1 or ranks[best[0]] - ranks[best[1]] >= 0.06):
            return best[0]
        return None


@lru_cache(maxsize=1)
def load_questions() -> QuestionBank:
    source = (_DATA / "faq.md").read_text(encoding="utf-8-sig")
    titles = re.findall(r"^## Q: (.+)$", source, re.MULTILINE)
    return QuestionBank(titles, json.loads((_DATA / "sales_questions.json").read_text(encoding="utf-8")))


class CustomerLanguage(SalesLanguage):
    def __init__(
        self, llm: LLMPort, bank: QuestionBank, *, courses: CourseApiPort | None = None,
        model_routing: bool = False, intent_fallback: bool = False,
    ):
        super().__init__(llm)
        self.bank = bank
        self.courses = courses
        self.intent_fallback = intent_fallback
        self.model_routing = model_routing

    def classify(self, message: str, state: dict) -> Interpretation:
        route = self.bank.match(message)
        if route is None and normalize(message) in {"再说一遍", "刚才说的是什么", "能再讲一遍吗"}:
            route = state.get("lastFaqTitle")
        if route in (None, "guide") and undecided_direction(message):
            return Interpretation(SalesIntent.DIRECTION_GUIDE, uncertain=True)
        if route is None:
            if has_capture_request(message) or re.search(
                r"(?:同意|请|麻烦|允许|愿意).{0,18}(?:联系我|登记我的|给我回电)", message,
            ):
                route = "consent"
            elif self._is_catalog_choice(message):
                route = "courses"
            elif self.model_routing:
                route = self._choose_title(message, state)
            elif self.intent_fallback:
                return super().classify(message, state)
        if route == "consent":
            return Interpretation(SalesIntent.LEAD_CAPTURE)
        if route == "courses":
            topics = tuple(word for word in ("调优", "部署", "数据库", "工程化") if word in message)
            return Interpretation(SalesIntent.COURSE_INTRO, course_topics=topics)
        if route == "catalog":
            return Interpretation(SalesIntent.DIRECTION_GUIDE, list_catalog=True)
        if route == "guide":
            return Interpretation(SalesIntent.DIRECTION_GUIDE)
        if route in self.bank.titles:
            pattern = r"发票|报名|合同|学费|优惠|有效期|服务多久|就业|录用|薪资|内推|留资|联系方式"
            enrollment = re.search(pattern, route)
            intent = SalesIntent.ENROLLMENT_FAQ if enrollment else SalesIntent.STUDY_FAQ
            return Interpretation(intent, faq_title=route)
        return Interpretation(SalesIntent.STUDY_FAQ, notice=UNSUPPORTED)

    def _is_catalog_choice(self, message: str) -> bool:
        if self.courses is None:
            return False
        choice = re.fullmatch(
            r"(?:我)?(?:想学|想看|想了解|介绍一下|推荐|改选|改学|换成|换到)?"
            r"\s*([\w +#.-]{1,48}?)(?:的?课(?:程)?)?[吗呢？?。！!\s]*", message.strip(),
        )
        if not choice:
            return False
        candidate = "".join(choice[1].casefold().split())
        try:
            tree = self.courses.get_all_subject()
        except InternalErrorException:
            return False
        for subject in tree:
            names = [subject["subjectName"], *(child["subSubjectName"] for child in subject["children"])]
            if any(candidate == "".join(name.casefold().split()) for name in names):
                return True
        return False

    def recommend(self, courses: Sequence[CourseSummary]) -> str:
        try:
            return super().recommend(courses)
        except LLMUnavailableException:
            return build_recommendation_reply(courses)

    def _choose_title(self, message: str, state: dict) -> str | None:
        prompt = ("你是课程售前客服。判断本轮问题。选课填 courses，选择方向填 guide。"
                  "FAQ 只能从提供的标题中选一个，且该条答案必须能回答问题。超范围、信息不足、"
                  "具体订单或无依据的承诺填 unsupported。禁止推测或生成答案。只输出含 route 的 JSON。")
        options = (_DATA / "faq.md").read_text(encoding="utf-8")
        user = json.dumps({"本轮": message, "上轮": state, "资料": options}, ensure_ascii=False)
        messages = [{"role": "system", "content": prompt}, {"role": "user", "content": user}]
        try:
            result = request_json(self._llm, messages, temperature=0, response_format="json_object",
                                  required_keys=["route"])
        except LLMUnavailableException:
            return None
        value = (result or {}).get("route")
        if isinstance(value, str) and value in self.bank.titles | {"guide", "courses"}:
            return value
        return None
