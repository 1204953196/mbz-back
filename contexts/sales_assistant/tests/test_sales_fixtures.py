"""校验第 1 步的接口样例与意图标注。"""

import json
import re
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from api.contracts.sales import SalesChatRequest, SalesChatResponse
from shared.infrastructure.web.response import ApiResponse

CHAT_PATH = "/api/v1/sales/chat"
FIXTURE_DIR = Path(__file__).with_name("fixtures")


@pytest.fixture(scope="module")
def chat_cases():
    return json.loads((FIXTURE_DIR / "chat_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def intent_cases():
    return json.loads((FIXTURE_DIR / "intent_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(
    ("name", "intent", "has_courses", "lead_captured"),
    [
        ("direction_follow_up", "direction_guide", False, False),
        ("course_recommendation", "course_intro", True, False),
        ("faq_with_source", "enrollment_faq", False, False),
        ("lead_capture", "lead_capture", False, True),
        ("no_matching_courses", "course_intro", False, False),
    ],
)
def test_success_fixture(chat_cases, name, intent, has_courses, lead_captured):
    case = chat_cases[name]
    request = case["request"]
    expected = case["response"]
    data = expected["data"]

    assert case["status"] == 200
    assert SalesChatRequest.model_validate(request).model_dump(by_alias=True) == request
    assert re.fullmatch(r"conv_[0-9a-f]{12}", request["conversationId"])
    assert ApiResponse.model_validate(expected).to_payload() == expected
    assert (expected["code"], expected["message"]) == (0, "ok")
    assert re.fullmatch(r"[0-9a-f]{12}", expected["traceId"])
    assert set(data) == {
        "reply", "intent", "subject", "subSubject", "courses",
        "leadCaptured", "leadId", "sessionId",
    }
    model = SalesChatResponse.model_validate(data)
    assert model.model_dump(by_alias=True, exclude_unset=True) == data

    assert data["sessionId"] == request["conversationId"]
    assert data["intent"] == intent
    assert bool(data["courses"]) is has_courses
    assert data["leadCaptured"] is lead_captured
    if lead_captured:
        assert re.fullmatch(r"lead_[0-9a-f]{12}", data["leadId"])
    else:
        assert data["leadId"] is None


def test_unselected_categories_default_to_null():
    response = SalesChatResponse(reply="可以先选一个学习方向。", intent="direction_guide")
    payload = response.model_dump(by_alias=True)
    assert payload["subject"] is None
    assert payload["subSubject"] is None


def test_missing_message_fixture_matches_http_validation(chat_cases, team_app_factory):
    case = chat_cases["missing_message"]
    request = case["request"]
    expected = case["response"]
    assert set(request) == {"conversationId", "userId", "context"}
    assert re.fullmatch(r"conv_[0-9a-f]{12}", request["conversationId"])
    assert re.fullmatch(r"[0-9a-f]{12}", expected["traceId"])

    with TestClient(team_app_factory()) as client:
        response = client.post(CHAT_PATH, json=request)
    assert response.status_code == case["status"] == 400
    actual = response.json()
    assert actual.keys() == expected.keys()
    assert actual["code"] == expected["code"] == 40000
    assert actual["message"] == expected["message"]
    assert actual["traceId"] == response.headers["X-Trace-Id"]
    assert re.fullmatch(r"[0-9a-f]{12}", actual["traceId"])
    # Pydantic 的校验文案随版本变化，定位字段仍须一致。
    assert [error["loc"] for error in actual["data"]] == [
        error["loc"] for error in expected["data"]
    ] == [["body", "message"]]
    assert all(error["msg"] for error in actual["data"])


@pytest.mark.parametrize(
    ("name", "expected_intent"),
    [
        ("ask_available_directions", "direction_guide"),
        ("undecided_between_directions", "direction_guide"),
        ("ask_for_go_courses", "course_intro"),
        ("ask_about_selected_course", "course_intro"),
        ("ask_enrollment_materials", "enrollment_faq"),
        ("ask_employment_guarantee", "enrollment_faq"),
        ("ask_about_self_study", "study_faq"),
        ("ask_study_duration", "study_faq"),
        ("consent_with_wechat", "lead_capture"),
        ("consent_with_previous_contact", "lead_capture"),
    ],
)
def test_intent_annotation(intent_cases, name, expected_intent):
    case = intent_cases[name]
    assert case["message"].strip()
    assert case["expectedIntent"] == expected_intent


def test_intent_fixture_coverage_and_follow_up_state(intent_cases):
    counts = Counter(case["expectedIntent"] for case in intent_cases.values())
    assert counts == {
        "direction_guide": 2,
        "course_intro": 2,
        "enrollment_faq": 2,
        "study_faq": 2,
        "lead_capture": 2,
    }
    assert len({case["message"] for case in intent_cases.values()}) == 10
    selected = intent_cases["ask_about_selected_course"]["previousState"]
    assert (selected["subjectId"], selected["subSubjectId"]) == ("sub_backend", "sub_go")
    previous = intent_cases["consent_with_previous_contact"]["previousMessages"]
    assert any(turn["role"] == "user" and "demo_go_followup" in turn["message"] for turn in previous)
