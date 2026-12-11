"""一轮营销咨询的编排。课程、模型、记忆、FAQ、留资和问答存储均可替换。"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol

from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.domain.direction import (
    DirectionState,
    GuideAction,
    GuideStage,
    Subject,
    SubSubject,
    advance_direction,
)
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.domain.recommendation import CourseSummary, build_recommendation_reply
from shared.common.exception.base import InternalErrorException
from shared.infrastructure.memory.port import MemoryPort

_MEMORY_TTL_SECONDS = 30 * 60


@dataclass(frozen=True)
class ChatTurn:
    conversation_id: str
    message: str
    user_id: str | None = None
    subject_id: str | None = None
    sub_subject_id: str | None = None


@dataclass(frozen=True)
class Interpretation:
    intent: SalesIntent
    uncertain: bool = False
    compare_directions: bool = False
    faq_title: str | None = None
    notice: str | None = None
    browse_courses: bool = False
    list_catalog: bool = False
    course_topics: tuple[str, ...] = ()


class ChatLanguagePort(Protocol):
    def classify(self, message: str, state: dict) -> Interpretation: ...

    def recommend(self, courses: list[CourseSummary]) -> str: ...


@dataclass(frozen=True)
class ChatReply:
    session_id: str
    reply: str
    state: DirectionState
    courses: list[dict] = field(default_factory=list)
    lead_id: str | None = None
    faq_title: str | None = None

    @property
    def intent(self) -> SalesIntent:
        return self.state.intent or SalesIntent.DIRECTION_GUIDE


def _payload(state: DirectionState) -> dict:
    return {
        "subjectId": state.subject_id, "subjectName": state.subject_name,
        "subSubjectId": state.sub_subject_id, "subSubjectName": state.sub_subject_name,
        "intent": state.intent.value if state.intent else None, "stage": state.stage.value,
    }


def _restore(raw: object) -> DirectionState:
    if not isinstance(raw, dict):
        return DirectionState()
    try:
        return DirectionState(
            raw.get("subjectId"), raw.get("subjectName"), raw.get("subSubjectId"), raw.get("subSubjectName"),
            SalesIntent(raw["intent"]) if raw.get("intent") else None,
            GuideStage(raw.get("stage", GuideStage.CLASSIFYING)),
        )
    except ValueError:
        return DirectionState()


def _mentions(
    turn: ChatTurn, tree: list[Subject], previous: DirectionState,
) -> tuple[str | None, str | None, bool]:
    """新选项以本轮消息为准，只接受当前目录能唯一定位的名称。"""
    target = re.split("改选|改学|换成|换到", turn.message)[-1]
    text = "".join(target.casefold().split())
    parents: set[str] = set()
    children: set[tuple[str, str]] = set()
    for subject in tree:
        if "".join(subject.name.casefold().split()) in text:
            parents.add(subject.id)
        for child in subject.children:
            if "".join(child.name.casefold().split()) in text:
                children.add((subject.id, child.id))
    if len(parents) > 1:
        return None, None, True
    primary = next(iter(parents), turn.subject_id)
    preferred = primary or previous.subject_id
    if children:
        under_parent = {pair for pair in children if pair[0] == preferred}
        if parents and not under_parent:
            return primary, None, True
        candidates = under_parent or children
        if len(candidates) > 1:
            return None, None, True
        primary, secondary = next(iter(candidates))
        return primary, secondary, False
    secondary = turn.sub_subject_id if not parents or primary == turn.subject_id else None
    return primary, secondary, False


def _ask_direction(tree: list[Subject], subject_id: str | None) -> str:
    selected = next((subject for subject in tree if subject.id == subject_id), None)
    if selected:
        choices = "、".join(child.name for child in selected.children)
        if choices:
            return f"已选{selected.name}，想了解哪个具体方向？可选方向有{choices}。"
        return "该分类暂无细分方向，可以请老师帮你确认。"
    choices = "、".join(subject.name for subject in tree)
    if choices:
        return f"你想了解哪个学习方向？可选方向有{choices}。"
    return "目前没有可选方向，可以请老师帮你确认。"


class SalesChat:
    """save_turn 一次保存到 sales_messages 的用户问题与助手答复。"""

    def __init__(
        self, language: ChatLanguagePort, courses: CourseApiPort, memory: MemoryPort, *,
        faq: Callable[[ChatTurn, DirectionState], FaqAnswer],
        capture: Callable[[ChatTurn, DirectionState], tuple[str, str | None]],
        save_turn: Callable[[ChatTurn, str, str | None], None],
    ) -> None:
        self._language = language
        self._courses = courses
        self._memory = memory
        self._faq = faq
        self._capture = capture
        self._save_turn = save_turn

    def chat(self, turn: ChatTurn) -> ChatReply:
        key = f"sales:{turn.conversation_id}"
        saved = self._memory.get(key)
        previous = _restore(saved)
        context = _payload(previous)
        if isinstance(saved, dict) and saved.get("lastFaqTitle"):
            context["lastFaqTitle"] = saved["lastFaqTitle"]
        decision = self._language.classify(turn.message, context)
        state = replace(previous, intent=decision.intent)
        if decision.notice:
            result = ChatReply(turn.conversation_id, decision.notice, state)
        elif decision.intent in (SalesIntent.ENROLLMENT_FAQ, SalesIntent.STUDY_FAQ):
            lookup = replace(turn, message=decision.faq_title) if decision.faq_title else turn
            answer = self._faq(lookup, state)
            result = ChatReply(turn.conversation_id, answer.reply, state, faq_title=answer.title)
        elif decision.intent == SalesIntent.LEAD_CAPTURE:
            text, lead_id = self._capture(turn, state)
            if lead_id:
                state = replace(state, stage=GuideStage.CAPTURED)
            result = ChatReply(turn.conversation_id, text, state, lead_id=lead_id)
        else:
            result = self._guide(turn, previous, decision)
        self._save_turn(turn, result.reply, result.faq_title)
        snapshot = _payload(result.state)
        if result.faq_title:
            snapshot["lastFaqTitle"] = result.faq_title
        self._memory.set(key, snapshot, ttl_seconds=_MEMORY_TTL_SECONDS)
        return result

    def _guide(self, turn: ChatTurn, previous: DirectionState, decision: Interpretation) -> ChatReply:
        try:
            tree = [
                Subject(node["subjectId"], node["subjectName"], tuple(
                    SubSubject(child["subSubjectId"], child["subSubjectName"]) for child in node["children"]
                ))
                for node in self._courses.get_all_subject()
            ]
        except InternalErrorException:
            return ChatReply(turn.conversation_id, "课程分类暂时查询失败，请稍后重试。", previous)
        if decision.list_catalog:
            names = [f"{item.name}（{'、'.join(child.name for child in item.children)}）" for item in tree]
            reply = "当前目录可选：" + "；".join(names) + "。" if names else "当前目录暂无可选方向。"
            return ChatReply(turn.conversation_id, reply, replace(previous, intent=decision.intent))
        if decision.intent == SalesIntent.DIRECTION_GUIDE and decision.compare_directions:
            state = replace(previous, intent=SalesIntent.DIRECTION_GUIDE)
            explanation = self._faq(turn, state)
            names = "、".join(subject.name for subject in tree)
            reply = f"当前目录有{names}。\n{explanation.reply}" if names else explanation.reply
            return ChatReply(turn.conversation_id, reply, state, faq_title=explanation.title)
        primary, secondary, ambiguous = _mentions(turn, tree, previous)
        if (decision.browse_courses and not ambiguous and len(tree) == 1 and len(tree[0].children) == 1
                and primary in (None, tree[0].id) and secondary is None):
            primary, secondary = tree[0].id, tree[0].children[0].id
        if ambiguous or decision.uncertain:
            state = replace(previous, intent=SalesIntent.DIRECTION_GUIDE, stage=GuideStage.CLASSIFYING)
            if previous.intent == SalesIntent.DIRECTION_GUIDE:
                return ChatReply(turn.conversation_id, "还没确定方向的话，可以请老师帮你一起选。", state)
            return ChatReply(turn.conversation_id, _ask_direction(tree, state.subject_id), state)
        guide = advance_direction(previous, tree, subject_id=primary, sub_subject_id=secondary)
        state = guide.state
        if guide.action != GuideAction.LOOK_UP_COURSES:
            return ChatReply(turn.conversation_id, _ask_direction(tree, state.subject_id), state)
        assert state.subject_id is not None and state.sub_subject_id is not None
        try:
            cards = self._courses.get_front_course_list(state.subject_id, state.sub_subject_id)
        except InternalErrorException:
            return ChatReply(turn.conversation_id, "课程列表暂时查询失败，请稍后重试。", state)
        if not cards:
            return ChatReply(turn.conversation_id, build_recommendation_reply([]), state)
        if decision.course_topics:
            cards = [card for card in cards if any(
                word in (card["courseName"] + (card.get("intro") or "")) for word in decision.course_topics
            )]
            if not cards:
                return ChatReply(turn.conversation_id, "当前方向的课程简介没有说明这一项。", state)
        summaries = [CourseSummary(card["courseName"], card.get("intro") or "") for card in cards]
        return ChatReply(
            turn.conversation_id, self._language.recommend(summaries),
            replace(state, stage=GuideStage.RECOMMENDED), cards,
        )
