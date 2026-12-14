"""通过课程端口核实用户问到的课程，区分目录事实、学习建议和未发布的细节。"""

from collections.abc import Iterator
from dataclasses import dataclass, field, replace

from contexts.sales_assistant.domain.catalog_questions import CatalogQuery, matches_technology
from contexts.sales_assistant.domain.direction import DirectionState, GuideStage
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


@dataclass
class CatalogAnswer:
    reply: str
    state: DirectionState
    cards: list[dict] = field(default_factory=list)


def iter_courses(
    courses: CourseApiPort, *, within: DirectionState | None = None,
    groups: set[tuple[str, str]] | None = None,
) -> Iterator[tuple[dict, dict, dict]]:
    """仅用当前目录中的成对分类 ID 读课程，每轮都验证选中方向和课程是否仍存在。"""
    for subject in courses.get_all_subject():
        if within and subject["subjectId"] != within.subject_id:
            continue
        for child in subject["children"]:
            if within and child["subSubjectId"] != within.sub_subject_id:
                continue
            if groups is not None and (subject["subjectId"], child["subSubjectId"]) not in groups:
                continue
            cards = courses.get_front_course_list(subject["subjectId"], child["subSubjectId"])
            for card in cards:
                if has_safe_course_name(card["courseName"]):
                    yield subject, child, {**card, "intro": sanitize_course_intro(card.get("intro"))}


def _content(cards: list[dict]) -> str:
    return build_recommendation_reply([CourseSummary(c["courseName"], c.get("intro") or "") for c in cards])


def related_courses(
    courses: CourseApiPort, matches: list[tuple[str, str, str]], previous: DirectionState,
) -> CatalogAnswer | None:
    if not matches:
        return None
    if not previous.sub_subject_id:
        directions = {
            (node["subjectId"], child["subSubjectId"]): child["subSubjectName"]
            for node in courses.get_all_subject() for child in node["children"]
            if not previous.subject_id or previous.subject_id == node["subjectId"]
        }
        names = []
        for primary, child, _ in matches:
            name = directions.get((primary, child))
            if name and not name.startswith("未列名") and name not in names:
                names.append(name)
        if names:
            choices = "、".join(names[:3])
            state = replace(previous, intent=SalesIntent.DIRECTION_GUIDE)
            return CatalogAnswer(f"与您的目标相关的方向有：{choices}。您想查看哪个方向的课程？", state)
        return None
    catalog = {card["courseId"]: card for _, _, card in iter_courses(courses, within=previous)}
    cards = [catalog[key] for _, _, key in matches if key in catalog][:3]
    if not cards:
        return None
    state = replace(previous, intent=SalesIntent.COURSE_INTRO, stage=GuideStage.RECOMMENDED)
    return CatalogAnswer(_content(cards), state, cards)


def _availability(terms: tuple[str, ...], cards: list[dict]) -> str:
    lines = []
    missing = False
    for term in terms:
        names = list(dict.fromkeys(
            c["courseName"] for c in cards if matches_technology(c["courseName"], term)
        ))
        if not names:
            missing = True
            lines.append(f"当前目录中没有找到名称包含 {term} 的课程。")
        else:
            examples = "、".join(f"《{name}》" for name in names[:3])
            lines.append(f"{term} 相关课程共 {len(names)} 门，包括{examples}。")
    if missing:
        lines.append(CONTACT_OPTION)
    return "\n".join(lines)


def _project(terms: tuple[str, ...], cards: list[dict], state: DirectionState) -> CatalogAnswer:
    # 先找明示的项目内容，再解释哪些基础技能可以迁移，不能据此宣称课程有该案例。
    topic = "和".join(terms)
    explicit = [c for c in cards if any(t in c["courseName"] + (c["intro"] or "") for t in terms)]
    if explicit:
        return CatalogAnswer(_content(explicit), state, explicit)
    skills = {
        "数据库": "保存交易数据和状态变更", "事务": "保持多步操作的数据一致性",
        "接口": "接收和校验业务请求",
    }
    # 单独的并发调优课与交易实现关系较弱，优先展示可以承载数据或业务逻辑的课程。
    notes, related = [], []
    for card in cards:
        facts = card["courseName"] + (card["intro"] or "")
        uses = [f"{k}可用于{v}" for k, v in skills.items() if k in facts]
        if uses:
            if "并发" in facts:
                uses.append("并发处理可用于应对同时提交的请求")
            notes.append(f"《{card['courseName']}》中的" + "，".join(uses) + "。")
            related.append(card)
    reply = f"所选方向的课程简介未明确列出{topic}模块。" + "".join(notes)
    reply += f"如需确认是否包含完整的{topic}案例，请向工作人员索取项目章节清单。"
    return CatalogAnswer(reply, state, related)


def _experience(
    terms: tuple[str, ...], rows: list[tuple[dict, dict, dict]], state: DirectionState,
) -> CatalogAnswer:
    source, target = terms
    matched = [(s, d, c) for s, d, c in rows if matches_technology(c["courseName"], target)]
    if not matched:
        return CatalogAnswer(_availability((target,), []), state)
    if len({(s["subjectId"], d["subSubjectId"]) for s, d, _ in matched}) > 1:
        return CatalogAnswer(_availability((target,), [c for _, _, c in matched]) + "您想比较哪几门？", state)
    subject, child, _ = matched[0]
    selected = DirectionState(subject["subjectId"], subject["subjectName"], child["subSubjectId"],
                              child["subSubjectName"], SalesIntent.COURSE_INTRO, GuideStage.RECOMMENDED)
    cards = [c for _, _, c in matched]
    text = f"结合您的 {source} 经验，可以重点比较 {target} 的项目实现方式和性能优化方法。\n"
    for card in cards:
        intro = card.get("intro") or ""
        if any(k in intro for k in ("性能", "调优", "内存模型")):
            text += f"如果已能独立开发 {target} 服务，可关注性能分析。"
        elif any(k in intro for k in ("数据库", "部署", "工程化")):
            text += f"若还不熟悉 {target} 项目，可以对照已有经验了解从开发到部署的流程。"
        text += _content([card]) + "\n"
    return CatalogAnswer(text + f"您是否已经用 {target} 独立完成过项目？", selected, cards)


def answer_catalog(
    courses: CourseApiPort, query: CatalogQuery, previous: DirectionState, last_course: str | None,
) -> CatalogAnswer:
    state = replace(previous, intent=SalesIntent.COURSE_INTRO)
    if query.kind == "missing":
        return CatalogAnswer(
            "仅凭卡片中没有显示，暂时无法判断原因。请提供课程全名，我可以按名称核对。"
            "查询成功但没有匹配时会提示未找到课程，目录服务异常时会提示查询失败，请稍后重试。", state,
        )
    local = query.kind in ("other", "project")
    if local and not previous.sub_subject_id:
        return CatalogAnswer("请提供您正在比较的课程全名或已选方向，以便核对相关课程。", state)
    if query.kind == "other":
        if query.terms:
            last_course = query.terms[0] if len(query.terms) == 1 else None
        if not last_course:
            return CatalogAnswer("请提供您已了解的那门课程全名，我会只介绍同方向的其他课程。", state)
    try:
        rows = list(iter_courses(courses, within=previous if local else None))
    except InternalErrorException:
        return CatalogAnswer("课程目录暂时查询失败，请稍后重试。", state)
    cards = [card for _, _, card in rows]
    if query.kind == "other":
        if not any(c["courseName"] == last_course for c in cards):
            return CatalogAnswer("上次查看的课程已不在当前列表中，请提供课程全名以便重新核对。", state)
        others = [c for c in cards if c["courseName"] != last_course]
        if not others:
            return CatalogAnswer("该方向目前没有查到其他课程。" + CONTACT_OPTION, state)
        return CatalogAnswer(_content(others), replace(state, stage=GuideStage.RECOMMENDED), others)
    if query.kind == "project":
        return _project(query.terms, cards, state)
    if query.kind == "experience":
        return _experience(query.terms, rows, state)
    # 跨方向查名只列当前匹配结果，保留访客已经选定的方向。
    return CatalogAnswer(_availability(query.terms, cards), state)
