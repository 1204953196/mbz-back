"""一轮营销咨询的编排。课程、模型、记忆、FAQ、留资和问答存储均可替换。"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from typing import Protocol

from contexts.sales_assistant.application.catalog import answer_catalog, iter_courses, related_courses
from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.domain.catalog_questions import (
    catalog_query,
    direction_term,
    is_technology_name,
    prerequisite_answer,
    prerequisite_target,
)
from contexts.sales_assistant.domain.contacts import redact_contacts
from contexts.sales_assistant.domain.course_details import (
    bare_course_name,
    course_consultation,
    course_detail_question,
    course_goal,
    course_name_key,
    course_title_matches,
    course_title_term,
    unnamed_course_intro,
)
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
from contexts.sales_assistant.domain.recommendation import (
    CourseSummary,
    build_recommendation_reply,
    has_safe_course_name,
    sanitize_course_intro,
)
from contexts.sales_assistant.domain.reply_text import CONTACT_OPTION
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
    list_catalog: bool = False
    course_topics: tuple[str, ...] = ()
    additional_faq_titles: tuple[str, ...] = ()
    needs_confirmation: bool = False
    repeat_previous: bool = False
    requested_direction: str | None = None
    kb_answers: tuple[FaqAnswer, ...] = ()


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
    additional_faq_titles: tuple[str, ...] = ()
    #: D-20：kb 向量通道命中的来源明细（FAQ 直答时为空，落库仍走标题）
    sources: tuple[dict, ...] = ()
    suggested_ids: tuple[str, ...] = ()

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
            selection_confirmed=raw.get("selectionConfirmed") is True,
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
    secondary = None if parents else turn.sub_subject_id
    return primary, secondary, False


def _display_names(*names: str) -> str:
    """目录中未命名的分类仍可按 ID 选课，但答复中只列出正式名称。"""
    return "、".join(name for name in names if not name.startswith(("未列名分类 ", "未列名方向 ")))


def _catalog_line(subject: Subject) -> str:
    if subject.name == "本地演示课程":
        return ""
    name = _display_names(subject.name)
    children = _display_names(*(child.name for child in subject.children))
    return f"{name}（{children}）" if name and children else name or children


def _choices(prompt: str, names: list[str]) -> str:
    # 普通文本客户端也可直接阅读，门户会将每个独立的列表项显示为可选按钮。
    return "\n".join([prompt, *(f"- {name}" for name in names)])


def _ask_direction(tree: list[Subject], subject_id: str | None) -> str:
    selected = next((subject for subject in tree if subject.id == subject_id), None)
    if selected:
        choices = [child.name for child in selected.children if _display_names(child.name)]
        if choices:
            category = _display_names(selected.name) or "该分类"
            return _choices(f"您对{category}的哪个方向感兴趣？选好后，我会推荐对应的课程。", choices)
        return "您可以直接提供课程名称，或联系工作人员确认课程安排。"
    choices = [s.name for s in tree if _display_names(s.name) and s.name != "本地演示课程"]
    if choices:
        return _choices("您想学哪类课程？我可以按学习方向帮您选课。", choices)
    return "暂时没有可选的学习方向，请联系工作人员确认课程安排。"


class SalesChat:
    """save_turn 一次保存到 sales_messages 的用户问题与助手答复。"""

    def __init__(
        self, language: ChatLanguagePort, courses: CourseApiPort, memory: MemoryPort, *,
        faq: Callable[[ChatTurn, DirectionState], FaqAnswer],
        capture: Callable[[ChatTurn, DirectionState], tuple[str, str | None]],
        save_turn: Callable[
            [ChatTurn, str, str | tuple[str, ...] | list[dict] | None], None
        ],
        course_intro: Callable[[str, str], str | None] | None = None,
        course_search: Callable[[str], list[tuple[str, str, str]]] | None = None,
        title_groups: Callable[[str], set[tuple[str, str]]] | None = None,
    ) -> None:
        self._language = language
        self._courses = courses
        self._memory = memory
        self._faq = faq
        self._capture = capture
        self._save_turn = save_turn
        self._course_intro = course_intro
        self._course_search = course_search
        self._title_groups = title_groups

    def chat(self, turn: ChatTurn) -> ChatReply:
        key = f"sales:{turn.conversation_id}"
        saved = self._memory.get(key)
        previous = _restore(saved)
        context = _payload(previous)
        last_faq = {}
        if isinstance(saved, dict) and saved.get("lastFaqTitle"):
            for name in ("lastFaqTitle", "lastFaqTitles", "lastFaqQuestion", "lastFaqNeedsConfirmation"):
                if name in saved:
                    last_faq[name] = saved[name]
        context.update(last_faq)
        if isinstance(saved, dict) and isinstance(saved.get("lastReply"), str):
            context["lastReply"] = saved["lastReply"]
        last_course = saved.get("lastCourseName") if isinstance(saved, dict) else None
        # 明确选分类优先于按学习目标检索，避免把“推荐人工智能的课”当成课程全文检索。
        if turn.message.strip() == "换个分类":
            previous = DirectionState()
            decision = Interpretation(SalesIntent.DIRECTION_GUIDE)
        else:
            decision = self._direction_choice(turn.message)
        course_answer = None if decision else self._course_inquiry(turn, previous, last_course)
        if not decision:
            decision = (Interpretation(SalesIntent.COURSE_INTRO) if course_answer
                        else self._language.classify(turn.message, context))
        state = replace(previous, intent=decision.intent)
        if course_answer:
            result = course_answer
            if (previous.selection_confirmed and previous.subject_id == result.state.subject_id
                    and previous.sub_subject_id == result.state.sub_subject_id):
                result = replace(result, state=replace(result.state, selection_confirmed=True))
        elif decision.notice:
            result = ChatReply(turn.conversation_id, decision.notice, state)
        elif decision.intent in (SalesIntent.ENROLLMENT_FAQ, SalesIntent.STUDY_FAQ):
            result = self._answer_faq(turn, state, decision)
        elif decision.intent == SalesIntent.LEAD_CAPTURE:
            text, lead_id = self._capture(turn, state)
            if lead_id:
                state = replace(state, stage=GuideStage.CAPTURED)
            result = ChatReply(turn.conversation_id, text, state, lead_id=lead_id)
        else:
            suggestions = saved.get("suggestedIds", ()) if isinstance(saved, dict) else ()
            result = self._guide(turn, previous, decision, suggestions)
        snapshot = _payload(result.state)
        if result.state.selection_confirmed:
            snapshot["selectionConfirmed"] = True
        if result.suggested_ids:
            snapshot["suggestedIds"] = result.suggested_ids
        if len(result.courses) == 1:
            snapshot["lastCourseName"] = result.courses[0]["courseName"]
        elif (last_course and not result.courses and result.faq_title
                and previous.subject_id == result.state.subject_id
                and previous.sub_subject_id == result.state.sub_subject_id):
            # 插入普通 FAQ 不等于改选课程，后续指代仍需用当前目录核实。
            snapshot["lastCourseName"] = last_course
        sources: str | tuple[str, ...] | list[dict] | None = result.faq_title
        if result.faq_title:
            titles = (result.faq_title, *result.additional_faq_titles)
            snapshot["lastFaqTitle"] = result.faq_title
            snapshot["lastFaqTitles"] = list(titles)
            question = last_faq.get("lastFaqQuestion") if decision.repeat_previous else None
            snapshot["lastFaqQuestion"] = question or redact_contacts(turn.message)[:500]
            snapshot["lastFaqNeedsConfirmation"] = decision.needs_confirmation
            if result.additional_faq_titles:
                sources = titles
            if result.sources:
                # D-20：kb 命中时落来源明细（sourceType=kb）
                sources = [dict(item) for item in result.sources]
        else:
            snapshot["lastReply"] = redact_contacts(result.reply)
        self._save_turn(turn, result.reply, sources)
        self._memory.set(key, snapshot, ttl_seconds=_MEMORY_TTL_SECONDS)
        return result

    def _direction_choice(self, message: str) -> Interpretation | None:
        term = direction_term(message)
        if term is None:
            return None
        if not term:
            return Interpretation(SalesIntent.COURSE_INTRO)
        try:
            tree = self._courses.get_all_subject()
        except InternalErrorException:
            return None
        for subject in tree:
            name = subject["subjectName"]
            parent = course_name_key(name)
            if term == parent:
                return Interpretation(SalesIntent.DIRECTION_GUIDE, requested_direction=name)
            for child in subject["children"]:
                label = child["subSubjectName"]
                key = course_name_key(label)
                if term == key:
                    return Interpretation(SalesIntent.COURSE_INTRO, requested_direction=label)
                if term in (parent + key, parent + "的" + key, parent + "下的" + key, parent + "→" + key):
                    return Interpretation(SalesIntent.COURSE_INTRO, requested_direction=name + "的" + label)
        return None

    def _course_inquiry(
        self, turn: ChatTurn, previous: DirectionState, last_course: str | None,
    ) -> ChatReply | None:
        consultation = course_consultation(turn.message, last_course)
        if consultation:
            name, audience, enrollment = consultation
            detail = self._course_detail(turn, previous, (name, "audience" if audience else "overview", True))
            if not enrollment or not detail or not detail.courses:
                return detail
            # 仅在唯一命中在售课程后追加已审核的报名答复，同一轮保留课程卡和 FAQ 出处。
            faq = self._answer_faq(turn, detail.state, self._language.classify("报名流程", {}))
            return replace(faq, courses=detail.courses, reply=f"{detail.reply}\n\n{faq.reply}")
        if not (turn.subject_id or turn.sub_subject_id) and unnamed_course_intro(turn.message):
            if last_course:
                return self._course_detail(turn, previous, (last_course, "intro", True))
            return ChatReply(
                turn.conversation_id, "您想了解哪门课程？请直接输入课程名，我可以为您介绍课程内容。",
                replace(previous, intent=SalesIntent.COURSE_INTRO),
            )
        target = prerequisite_target(turn.message, last_course)
        if target:
            return self._course_detail(turn, previous, (target, "requirements", True))
        inquiry = catalog_query(turn.message)
        if self._course_search and (not inquiry or inquiry.kind == "availability"):
            goal = course_goal(turn.message)
            if goal:
                try:
                    matches = self._course_search(goal)
                    related = related_courses(self._courses, matches, previous)
                except InternalErrorException:
                    return ChatReply(turn.conversation_id, "课程目录暂时查询失败，请稍后重试。", previous)
                if related:
                    pending = () if related.cards else tuple(key for _, _, key in matches)
                    return ChatReply(turn.conversation_id, related.reply, related.state, related.cards,
                                     suggested_ids=pending)
                if not inquiry:
                    text = "暂时没有查到符合这个目标的课程。您可以换个关键词再试。" + CONTACT_OPTION
                    return ChatReply(turn.conversation_id, text, previous)
        if inquiry:
            answer = answer_catalog(self._courses, inquiry, previous, last_course)
            return ChatReply(turn.conversation_id, answer.reply, answer.state, answer.cards)
        detail = course_detail_question(turn.message, last_course)
        if detail:
            return self._course_detail(turn, previous, detail)
        name = bare_course_name(turn.message)
        if not name or not self._title_groups:
            return None
        target = course_name_key(name)
        try:
            groups = self._title_groups(target)
            if not groups and not is_technology_name(course_title_term(target)):
                return None
            for parent in self._courses.get_all_subject():
                names = [parent["subjectName"], *(child["subSubjectName"] for child in parent["children"])]
                if any(course_name_key(label) == target for label in names):
                    return None
        except InternalErrorException:
            return None
        return self._course_detail(turn, previous, (name, "intro", True), groups=groups)

    def _course_detail(
        self, turn: ChatTurn, previous: DirectionState, query: tuple[str, str, bool],
        *, groups: set[tuple[str, str]] | None = None,
    ) -> ChatReply | None:
        name, field, explicit = query
        target = course_name_key(name)
        state = replace(previous, intent=SalesIntent.COURSE_INTRO)
        matches = []
        try:
            for subject, child, card in iter_courses(self._courses, groups=groups):
                key = course_name_key(card["courseName"])
                if course_title_matches(target, card["courseName"], bare=groups is not None):
                    matches.append((key == target, subject, child, card))
        except InternalErrorException:
            if explicit:
                return ChatReply(turn.conversation_id, "课程目录暂时查询失败，请稍后重试。", state)
            return None
        exact = [item for item in matches if item[0]]
        matches = exact or matches
        if not matches:
            if explicit or (field == "intro" and is_technology_name(course_title_term(target))):
                reply = f"没有找到《{name}》。请核对课程全名。" + CONTACT_OPTION
                return ChatReply(turn.conversation_id, reply, state)
            return None
        if len(matches) > 1:
            options = []
            for _, parent, child, card in matches:
                direction = _display_names(parent["subjectName"], child["subSubjectName"])
                title = f"《{card['courseName']}》"
                options.append(f"{title}（{direction}）" if direction else title)
            names = "、".join(options)
            reply = f"有多门课程符合您提供的名称，包括{names}。请问您想了解哪一门？"
            return ChatReply(turn.conversation_id, reply, state)
        _, parent, child, card = matches[0]
        duration = card.get("durationMinutes")
        intro = card.get("intro")
        if field != "duration" and self._course_intro and (field != "overview" or not intro):
            try:
                original = self._course_intro(card["courseId"], card["courseName"])
            except InternalErrorException:
                return ChatReply(turn.conversation_id, "课程简介暂时查询失败，请稍后重试。", state)
            intro = sanitize_course_intro(original) or intro
        if field == "duration":
            fact = f"的课程时长为 {duration} 分钟。" if duration else "的时长待确认，请联系工作人员核实。"
        elif field == "requirements":
            fact = prerequisite_answer(intro or "")
        else:
            # 组合咨询优先展示目录中的短简介，先修条件仍查完整原文。
            summary = card.get("intro") if field in {"overview", "audience"} else None
            fact = summary or intro or "的课程简介暂未公布，请联系工作人员了解具体内容。"
            if field == "audience" and intro:
                requirement = prerequisite_answer(intro).removeprefix("的")
                if requirement not in fact:
                    fact += "\n\n" + requirement
        state = DirectionState(parent["subjectId"], parent["subjectName"], child["subSubjectId"],
                               child["subSubjectName"], SalesIntent.COURSE_INTRO, GuideStage.RECOMMENDED)
        return ChatReply(turn.conversation_id, f"《{card['courseName']}》{fact}", state, [card])

    def _answer_faq(self, turn: ChatTurn, state: DirectionState, decision: Interpretation) -> ChatReply:
        queries = (decision.faq_title or turn.message, *decision.additional_faq_titles)
        retrieved = {item.title: item for item in decision.kb_answers}
        answers = [
            retrieved.get(query) or self._faq(replace(turn, message=query), state) for query in queries
        ]
        titles = [answer.title for answer in answers if answer.title]
        sections = list(dict.fromkeys(answer.reply for answer in answers))
        # 单个条目已给出具体核对办法时，保留该办法并省去重复的通用提醒。
        has_verification_step = any(
            re.search(
                r"(?:请|建议)[^。！？\n]{0,24}(?:联系工作人员|索取|核对|核实|确认当期)"
                r"|请以[^。！？\n]{1,32}为准", section,
            )
            for section in sections
        )
        if decision.needs_confirmation and not has_verification_step:
            sections.append("如需确认您的具体安排，请联系工作人员核实。")
        kb_sources = tuple(
            {
                "sourceType": answer.source_type,
                "title": answer.title,
                **(answer.source_ref or {}),
            }
            for answer in answers
            if answer.title
        ) if any(a.source_type == "kb" for a in answers) else ()
        return ChatReply(
            turn.conversation_id, "\n\n".join(sections), state,
            faq_title=titles[0] if titles else None, additional_faq_titles=tuple(titles[1:]),
            sources=kb_sources,
        )

    def _guide(
        self, turn: ChatTurn, previous: DirectionState, decision: Interpretation,
        suggestions: tuple[str, ...],
    ) -> ChatReply:
        try:
            tree = [
                Subject(node["subjectId"], node["subjectName"], tuple(
                    SubSubject(child["subSubjectId"], child["subSubjectName"]) for child in node["children"]
                ))
                for node in self._courses.get_all_subject()
            ]
        except InternalErrorException:
            return ChatReply(turn.conversation_id, "课程分类暂时查询失败，请稍后重试。", previous)
        if decision.requested_direction:
            turn = replace(turn, message=decision.requested_direction, subject_id=None, sub_subject_id=None)
        primary, secondary, ambiguous = _mentions(turn, tree, previous)
        if decision.list_catalog and not secondary and not ambiguous:
            names = [line for item in tree if (line := _catalog_line(item))]
            reply = "课程目录提供以下学习方向。\n" + "\n".join(names) if names else _ask_direction(tree, None)
            return ChatReply(turn.conversation_id, reply, replace(previous, intent=decision.intent))
        if decision.intent == SalesIntent.DIRECTION_GUIDE and decision.compare_directions:
            state = replace(previous, intent=SalesIntent.DIRECTION_GUIDE)
            explanation = self._faq(turn, state)
            names = _display_names(*(subject.name for subject in tree))
            reply = f"目前可选的学习方向有{names}。\n{explanation.reply}" if names else explanation.reply
            return ChatReply(turn.conversation_id, reply, state, faq_title=explanation.title)
        if ambiguous or decision.uncertain:
            state = replace(previous, intent=SalesIntent.DIRECTION_GUIDE, stage=GuideStage.CLASSIFYING,
                            selection_confirmed=False)
            if previous.intent == SalesIntent.DIRECTION_GUIDE:
                reply = "如需选课建议，可请课程老师结合您的基础和目标推荐方向。"
                return ChatReply(turn.conversation_id, reply, state)
            return ChatReply(turn.conversation_id, _ask_direction(tree, state.subject_id), state)
        # 重新点选一级时即使大类相同，也要退出上一岗位及其候选课程。
        if primary and not secondary and (decision.requested_direction or not previous.selection_confirmed):
            previous = DirectionState()
            suggestions = ()
        guide = advance_direction(previous, tree, subject_id=primary, sub_subject_id=secondary)
        confirmed = bool(guide.state.subject_id and (primary or secondary or previous.selection_confirmed))
        state = replace(guide.state, selection_confirmed=confirmed)
        if guide.action != GuideAction.LOOK_UP_COURSES:
            return ChatReply(turn.conversation_id, _ask_direction(tree, state.subject_id), state,
                             suggested_ids=suggestions if guide.action == GuideAction.ASK_SUB_SUBJECT else ())
        assert state.subject_id is not None and state.sub_subject_id is not None
        try:
            cards = self._courses.get_front_course_list(state.subject_id, state.sub_subject_id)
        except InternalErrorException:
            return ChatReply(turn.conversation_id, "课程列表暂时查询失败，请稍后重试。", state)
        cards = [
            {**card, "intro": sanitize_course_intro(card.get("intro"))}
            for card in cards if has_safe_course_name(card["courseName"])
        ]
        if not cards:
            alternatives = [
                c.name for s in tree if s.id == state.subject_id for c in s.children
                if c.id != state.sub_subject_id and _display_names(c.name)
            ]
            if alternatives and _display_names(state.sub_subject_name or ""):
                reply = _choices(f"「{state.sub_subject_name}」目前没有匹配的课程。您也可以看看同类方向：",
                                 alternatives)
                return ChatReply(turn.conversation_id, reply, state)
            return ChatReply(turn.conversation_id, build_recommendation_reply([]), state)
        if suggestions and not decision.course_topics:
            by_id = {card["courseId"]: card for card in cards}
            cards = [by_id[key] for key in suggestions if key in by_id][:3] or cards
        if decision.course_topics:
            cards = [card for card in cards if any(
                word in (card["courseName"] + (card.get("intro") or "")) for word in decision.course_topics
            )]
            if not cards:
                reply = "该方向暂时没有查到符合这些条件的课程。" + CONTACT_OPTION
                return ChatReply(turn.conversation_id, reply, state)
        summaries = [CourseSummary(card["courseName"], card.get("intro") or "") for card in cards]
        reply = self._language.recommend(summaries)
        if decision.requested_direction and len(cards) > 1 and _display_names(state.sub_subject_name or ""):
            reply = f"想学「{state.sub_subject_name}」，可以看看这 {len(cards)} 门课。\n{reply}"
        return ChatReply(turn.conversation_id, reply, replace(state, stage=GuideStage.RECOMMENDED), cards)
