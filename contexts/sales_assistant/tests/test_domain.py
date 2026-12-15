"""营销 D1/D2 领域规则的离线测试。"""

from inspect import signature
from typing import get_type_hints

import pytest
from pydantic import ValidationError

from contexts.sales_assistant.domain.direction import (
    DirectionState,
    GuideAction,
    GuideStage,
    Subject,
    SubSubject,
    advance_direction,
)
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.domain.leads import LeadFields, default_wechat
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.domain.recommendation import CourseSummary, build_recommendation_reply


def test_default_wechat_falls_back_to_phone_digits() -> None:
    fields = LeadFields(phone="138-0000-8000")
    assert default_wechat(fields).wechat == "13800008000"
    keep = LeadFields(phone="13800008000", wechat="demo_go")
    assert default_wechat(keep).wechat == "demo_go"
    assert default_wechat(LeadFields(wechat="demo_go")).wechat == "demo_go"


GO = SubSubject("sub_go", "Go 后端")
JAVA = SubSubject("sub_java", "Java 后端")
VUE = SubSubject("sub_vue", "Vue 前端")
CATALOG = (
    Subject("sub_backend", "后端开发", (GO, JAVA)),
    Subject("sub_frontend", "前端开发", (VUE,)),
)


def test_course_port_keeps_frozen_signatures() -> None:
    assert tuple(signature(CourseApiPort.get_all_subject).parameters) == ("self",)
    assert get_type_hints(CourseApiPort.get_all_subject) == {"return": list[dict]}
    assert tuple(signature(CourseApiPort.get_front_course_list).parameters) == (
        "self", "subject_id", "sub_subject_id",
    )
    assert get_type_hints(CourseApiPort.get_front_course_list) == {
        "subject_id": str, "sub_subject_id": str, "return": list[dict],
    }


def test_sales_intent_values_match_frozen_contract() -> None:
    assert {intent.value for intent in SalesIntent} == {
        "direction_guide", "course_intro", "enrollment_faq", "study_faq", "lead_capture",
    }


@pytest.mark.parametrize("subject_id", [None, "sub_unknown"])
def test_asks_for_primary_and_ignores_secondary_without_it(subject_id: str | None) -> None:
    result = advance_direction(DirectionState(), CATALOG, subject_id=subject_id, sub_subject_id=GO.id)
    assert result.action is GuideAction.ASK_SUBJECT
    assert result.state == DirectionState(intent=SalesIntent.DIRECTION_GUIDE)


def test_asks_for_secondary_then_allows_course_lookup() -> None:
    first = advance_direction(DirectionState(), CATALOG, subject_id="sub_backend")
    assert first.action is GuideAction.ASK_SUB_SUBJECT
    assert first.state.subject_name == "后端开发"
    assert first.state.sub_subject_id is None
    assert first.state.intent is SalesIntent.DIRECTION_GUIDE

    second = advance_direction(first.state, CATALOG, sub_subject_id=GO.id)
    assert second.action is GuideAction.LOOK_UP_COURSES
    assert second.state == DirectionState(
        subject_id="sub_backend",
        subject_name="后端开发",
        sub_subject_id=GO.id,
        sub_subject_name=GO.name,
        intent=SalesIntent.COURSE_INTRO,
    )


@pytest.mark.parametrize("sub_subject_id", [None, GO.id])
def test_switching_primary_discards_stale_secondary(sub_subject_id: str | None) -> None:
    previous = DirectionState(
        "sub_backend", "后端开发", GO.id, GO.name, SalesIntent.COURSE_INTRO, GuideStage.RECOMMENDED,
    )
    result = advance_direction(previous, CATALOG, subject_id="sub_frontend", sub_subject_id=sub_subject_id)
    assert result.action is GuideAction.ASK_SUB_SUBJECT
    assert result.state == DirectionState(
        subject_id="sub_frontend", subject_name="前端开发", intent=SalesIntent.DIRECTION_GUIDE,
    )
    assert previous.sub_subject_id == GO.id


def test_can_switch_both_levels_when_the_pair_is_valid() -> None:
    previous = DirectionState("sub_backend", "后端开发", GO.id, GO.name)
    result = advance_direction(previous, CATALOG, subject_id="sub_frontend", sub_subject_id=VUE.id)
    assert result.action is GuideAction.LOOK_UP_COURSES
    assert (result.state.subject_id, result.state.sub_subject_id) == ("sub_frontend", VUE.id)


def test_reselecting_primary_preserves_valid_secondary_but_changing_it_resets_stage() -> None:
    previous = DirectionState(
        "sub_backend", "后端开发", GO.id, GO.name, SalesIntent.COURSE_INTRO, GuideStage.RECOMMENDED,
    )
    same = advance_direction(previous, CATALOG, subject_id="sub_backend")
    assert same.action is GuideAction.LOOK_UP_COURSES
    assert same.state == previous

    changed = advance_direction(same.state, CATALOG, sub_subject_id=JAVA.id)
    assert changed.action is GuideAction.LOOK_UP_COURSES
    assert changed.state.sub_subject_name == JAVA.name
    assert changed.state.stage is GuideStage.CLASSIFYING


def test_revalidates_the_saved_selection_against_the_current_catalog() -> None:
    previous = DirectionState("sub_backend", "后端开发", GO.id, GO.name)
    catalog = (Subject("sub_backend", "后端开发", (JAVA,)),)
    result = advance_direction(previous, catalog)
    assert result.action is GuideAction.ASK_SUB_SUBJECT
    assert result.state.sub_subject_id is None


def test_user_still_unsure_is_directed_to_an_advisor_without_looking_up_courses() -> None:
    previous = DirectionState("sub_backend", "后端开发")
    result = advance_direction(previous, CATALOG, sub_subject_id=GO.id, undecided=True)
    assert result.action is GuideAction.ASK_ADVISOR
    assert result.state == previous


@pytest.mark.parametrize(
    "restricted_text",
    [
        "售价 ￥199。",
        "限时免费。",
        "课程共 12 学时。",
        "每节 60 分钟。",
        "你应该先学 Java 再学 Go。",
        "保证就业。",
        "Java 后端工程师是你最应该选择的目标岗位。",
        "进中大型互联网公司没问题。",
        "学完就能拿到 offer。",
    ],
)
def test_recommendation_uses_course_name_and_content_and_omits_red_lines(restricted_text: str) -> None:
    reply = build_recommendation_reply(
        [CourseSummary("Go 后端开发实战", "涵盖并发与工程化。" + restricted_text)]
    )
    assert reply == "《Go 后端开发实战》涵盖并发与工程化。"


def test_recommendation_keeps_course_name_without_an_intro() -> None:
    assert build_recommendation_reply([CourseSummary("Go 后端开发实战")]) == "《Go 后端开发实战》。"


def test_recommendation_omits_a_title_containing_a_price() -> None:
    reply = build_recommendation_reply([CourseSummary("99 元 Go 后端课")])
    assert "匹配课程" in reply
    assert "99" not in reply


def test_no_matching_courses_says_so_and_invites_contact_details() -> None:
    reply = build_recommendation_reply([])
    assert "没有匹配" in reply
    assert "留下联系方式" in reply


def test_extracted_lead_accepts_phone_and_maps_the_frozen_field_names() -> None:
    result = LeadFields.model_validate({
        "phone": "  +86 138-0013-8000  ",
        "wechat": "  ",
        "intentSubject": " 后端开发 ",
        "intentPosition": "Go 工程师",
        "remark": " 想了解课程 ",
    })
    assert result.model_dump(by_alias=True) == {
        "phone": "+86 138-0013-8000",
        "wechat": None,
        "intentSubject": "后端开发",
        "intentPosition": "Go 工程师",
        "remark": "想了解课程",
    }


def test_extracted_lead_accepts_wechat_without_a_phone() -> None:
    result = LeadFields(wechat=" demo_go ")
    assert result.phone is None
    assert result.wechat == "demo_go"


@pytest.mark.parametrize(
    "payload",
    [
        {"phone": None, "wechat": "   ", "intentSubject": "后端开发"},
        {"phone": "电话号码待补充"},
        {"phone": "138"},
        {"phone": "138****8000"},
        {"phone": 13800138000},
        {"phone": "1" * 33},
        {"wechat": "demo go"},
        {"wechat": "w" * 65},
        {"wechat": "demo_go", "intentSubject": "后" * 256},
        {"wechat": "demo_go", "intentPosition": "岗" * 256},
        {"wechat": "demo_go", "remark": []},
        {"wechat": "demo_go", "vipReported": True},
    ],
)
def test_invalid_extracted_lead_is_rejected(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        LeadFields.model_validate(payload)


@pytest.mark.parametrize(("text", "expected"), [
    ("联系我 199-0000-0000。", "联系我 199****0000。"),
    ("电话：1234567。", "电话：****。"),
    ("微信号：test_contact；手机：19900000000", "微信号：****；手机：199****0000"),
    ("课程 96 分钟，Go 后端", "课程 96 分钟，Go 后端"),
])
def test_redact_contacts(text, expected):
    from contexts.sales_assistant.domain.contacts import redact_contacts

    assert redact_contacts(text) == expected
