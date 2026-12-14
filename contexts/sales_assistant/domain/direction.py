"""根据当前课程分类树推进两级方向引导，供咨询用例调用。"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from .intents import SalesIntent


@dataclass(frozen=True)
class SubSubject:
    """课程二级分类。"""

    id: str
    name: str


@dataclass(frozen=True)
class Subject:
    """课程一级分类及其下属方向。"""

    id: str
    name: str
    children: tuple[SubSubject, ...]


class GuideStage(StrEnum):
    """会话状态保存的阶段。"""

    CLASSIFYING = "classifying"
    RECOMMENDED = "recommended"
    CAPTURED = "captured"


@dataclass(frozen=True)
class DirectionState:
    """可跨轮次复用的分类选择。"""

    subject_id: str | None = None
    subject_name: str | None = None
    sub_subject_id: str | None = None
    sub_subject_name: str | None = None
    intent: SalesIntent | None = None
    stage: GuideStage = GuideStage.CLASSIFYING
    # 访客主动选择的方向可以用于留资。仅浏览课程时推得的分类不能视为求职意向。
    selection_confirmed: bool = False


class GuideAction(StrEnum):
    """分类引导对下一步的决定。"""

    ASK_SUBJECT = "ask_subject"
    ASK_SUB_SUBJECT = "ask_sub_subject"
    ASK_ADVISOR = "ask_advisor"
    LOOK_UP_COURSES = "look_up_courses"


@dataclass(frozen=True)
class GuideResult:
    """选择更新和本轮应采取的行动。"""

    state: DirectionState
    action: GuideAction


def advance_direction(
    previous: DirectionState,
    subjects: Sequence[Subject],
    *,
    subject_id: str | None = None,
    sub_subject_id: str | None = None,
    undecided: bool = False,
) -> GuideResult:
    """应用本轮明确选择，使用最新分类树复核保留的选择。"""
    if undecided:
        return GuideResult(previous, GuideAction.ASK_ADVISOR)

    selected_id = previous.subject_id if subject_id is None else subject_id
    subject = next((candidate for candidate in subjects if candidate.id == selected_id), None)
    if subject is None:
        return GuideResult(DirectionState(intent=SalesIntent.DIRECTION_GUIDE), GuideAction.ASK_SUBJECT)

    same_subject = subject.id == previous.subject_id
    child_id = previous.sub_subject_id if sub_subject_id is None and same_subject else sub_subject_id
    child = next((candidate for candidate in subject.children if candidate.id == child_id), None)
    if child is None:
        state = DirectionState(subject.id, subject.name, intent=SalesIntent.DIRECTION_GUIDE)
        return GuideResult(state, GuideAction.ASK_SUB_SUBJECT)

    same_direction = same_subject and child.id == previous.sub_subject_id
    state = DirectionState(
        subject_id=subject.id,
        subject_name=subject.name,
        sub_subject_id=child.id,
        sub_subject_name=child.name,
        intent=SalesIntent.COURSE_INTRO,
        stage=previous.stage if same_direction else GuideStage.CLASSIFYING,
    )
    return GuideResult(state, GuideAction.LOOK_UP_COURSES)
