"""报名、学习咨询与留资的离线验收。"""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.contracts.sales import SalesChatRequest
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.intents import SalesIntent
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.lead_capture import LeadCapture
from contexts.sales_assistant.infrastructure.lead_repository import LeadRepository, LocalVipReport
from contexts.sales_assistant.interface.support import support_response
from shared.infrastructure.db.models.leads import Lead
from shared.infrastructure.llm.fake import FakeLLMAdapter

CONV = "conv_0123456789ab"
PHONE = "138" + "0000" + "8000"
WECHAT = "demo_contact_01"
FIELDS = dict(phone=PHONE, wechat=None, intentSubject="后端开发", intentPosition=None, remark=None)
PHONE_TURN = f"我同意老师联系我，电话 {PHONE}，想了解后端开发。"


def test_faq_filters_unverified_hits_and_returns_only_the_answer(tmp_path):
    path = tmp_path / "faq.md"
    path.write_text(
        "## Q: 报名流程\nA: 请先填写报到信息。\n\n## Q: 课程回看\nA: 可以回看。\n",
        encoding="utf-8",
    )
    retrieval = Mock()
    def hit(title, answer, score, source="data/faq.md"):
        return dict(text=answer, score=score, metadata=dict(title=title, sourcePath=source))
    retrieval.search.return_value = [
        hit("报名流程", "请先填写报到信息。", 1, "data/docs/lesson.md"),
        hit("课程回看", "可以回看。", 0.49),
        hit("报名流程", "伪造优惠。", 0.99),
        hit("报名流程", "请先填写报到信息。", 0.5),
    ]
    service = FaqAnswers(retrieval, path, threshold=0.5)
    reply = service.answer("报名怎么办？")
    assert reply == "请先填写报到信息。"
    retrieval.search.assert_called_once_with("报名怎么办？", top_k=5, collection="sales_faq", threshold=0.5)
    retrieval.search.return_value = retrieval.search.return_value[:3]
    fallback = service.answer("报名怎么办？")
    assert "确认" in fallback and "联系方式" in fallback and "来源" not in fallback


@pytest.mark.parametrize(("title", "intent"), [
    ("可以开发票吗？", SalesIntent.ENROLLMENT_FAQ), ("课程适合零基础吗？", SalesIntent.STUDY_FAQ),
])
def test_local_faq_answers_in_frozen_response(title, intent):
    faq = FaqAnswers.local(threshold=0.35)
    request = SalesChatRequest(conversation_id=CONV, message=title)
    result = support_response(request, DirectionState(intent=intent), faq=faq, capture=Mock())
    data = result.model_dump(by_alias=True)
    assert data["reply"] == faq.answer(title)
    assert "来源" not in data["reply"] and title not in data["reply"]
    assert "随意编造" not in data["reply"]
    assert data["intent"] == intent and data["sessionId"] == CONV and data["leadCaptured"] is False


@pytest.fixture
def db(sales_db):
    return sales_db


def capture_request(engine, vip, message=PHONE_TURN, fields=FIELDS, conversation=CONV, llm=None):
    model = llm or FakeLLMAdapter(default_response=json.dumps(fields))
    capture = LeadCapture(model, LeadRepository(engine), vip)
    request = SalesChatRequest(conversation_id=conversation, message=message)
    return support_response(
        request, DirectionState(intent=SalesIntent.LEAD_CAPTURE), faq=Mock(), capture=capture
    )


@pytest.mark.parametrize("outcome", [True, False, RuntimeError("VIP unavailable")])
def test_retry_reuses_persisted_lead_and_receipt(db, outcome, capsys, caplog):
    vip = Mock()
    if isinstance(outcome, Exception):
        vip.report.side_effect = outcome
    else:
        vip.report.return_value = outcome
    first = capture_request(db, vip)
    retry = capture_request(db, vip)
    assert first.lead_captured and first.lead_id == retry.lead_id and first.reply == retry.reply
    assert PHONE not in first.reply and "138****8000" in first.reply
    assert ("未完成" in first.reply) == (outcome is not True)
    with Session(db) as session:
        row = session.scalars(select(Lead)).one()
        assert (row.id, row.phone, row.status, row.channel, row.conversation_id) == (
            first.lead_id, PHONE, "new", "web", CONV,
        )
        assert row.wechat == PHONE, "未填微信号时按手机号登记"
        assert row.vip_reported is (outcome is True)
    vip.report.assert_called_once_with(first.lead_id)
    output = capsys.readouterr()
    assert PHONE not in (output.out + output.err + caplog.text)


def test_simultaneous_clicks_use_two_connections_and_report_once(db):
    barrier = Barrier(2)
    vip = Mock()
    vip.report.return_value = True
    class SynchronizedExtractor(FakeLLMAdapter):
        def chat(self, *args, **kwargs):
            # 两个请求都已查无旧回执，才放行至各自的写事务。
            barrier.wait(timeout=5)
            return super().chat(*args, **kwargs)

    def send(_):
        llm = SynchronizedExtractor(default_response=json.dumps(FIELDS))
        return capture_request(db, vip, llm=llm)
    with ThreadPoolExecutor(2) as pool:
        first, second = pool.map(send, range(2))
    assert first.lead_id == second.lead_id and first.reply == second.reply and first.lead_captured
    vip.report.assert_called_once_with(first.lead_id)
    with Session(db) as session:
        assert len(session.scalars(select(Lead)).all()) == 1


@pytest.mark.parametrize("message", [
    f"朋友的微信是 {WECHAT}，请先介绍课程。",
    f"我不同意老师联系我。微信 {WECHAT}。",
    f"如果我同意老师联系我，会怎么用我的微信 {WECHAT}？",
    f"我同意老师联系我，但这个微信 {WECHAT} 是同学的。",
], ids=["third-party", "denied", "hypothetical", "classmate"])
def test_no_consent_or_third_party_never_writes(db, message):
    vip, llm = Mock(), FakeLLMAdapter()
    result = capture_request(db, vip, message=message, llm=llm)
    assert result.lead_id is None and not result.lead_captured
    assert llm.call_count == 0
    vip.report.assert_not_called()
    with Session(db) as session:
        assert session.scalar(select(Lead.id)) is None


@pytest.mark.parametrize("bad", [
    "not json", '{"phone":null}', json.dumps(dict(FIELDS, phone=PHONE[:-1])),
    json.dumps(dict(FIELDS, wechat="invented")), json.dumps(dict(FIELDS, phone=int(PHONE))),
    json.dumps(dict(FIELDS, status="new")),
], ids=["malformed", "missing-fields", "truncated-phone", "invented-wechat", "numeric-phone", "extra-key"])
def test_two_invalid_extractions_do_not_persist_or_report(db, bad, capsys, caplog):
    vip, llm = Mock(), FakeLLMAdapter(default_response=bad)
    result = capture_request(db, vip, llm=llm)
    assert llm.call_count == 2 and not result.lead_captured and result.lead_id is None
    vip.report.assert_not_called()
    with Session(db) as session:
        assert session.scalar(select(Lead.id)) is None
    output = capsys.readouterr()
    assert PHONE not in output.out + output.err + caplog.text


def test_wechat_only_and_different_conversations(db):
    fields = dict(FIELDS, phone=None, wechat=WECHAT)
    message = f"请记下我的微信 {WECHAT}，我同意老师联系我。"
    a = capture_request(db, LocalVipReport(), message, fields)
    b = capture_request(db, LocalVipReport(), message, fields, "conv_fedcba987654")
    assert a.lead_id != b.lead_id and a.lead_captured and b.lead_captured
    assert WECHAT not in a.reply


def test_retry_after_lost_response_works_even_when_extractor_is_unavailable(db):
    vip, retry_model = Mock(), FakeLLMAdapter()
    vip.report.return_value = False
    first = capture_request(db, vip)
    retry = capture_request(db, vip, message=PHONE_TURN.replace(PHONE, "138-0000-8000"), llm=retry_model)
    assert retry.lead_captured and retry.lead_id == first.lead_id and retry.reply == first.reply
    assert retry_model.call_count == 0
    vip.report.assert_called_once_with(first.lead_id)


@pytest.mark.parametrize(("message", "fields"), [
    (f"我同意老师联系我。订单号是 {PHONE}，请告诉我怎么补电话。", FIELDS),
    (f"我同意老师联系我，微信 {WECHAT}。", dict(FIELDS, phone=None, wechat=WECHAT[:-1])),
    (f"我同意老师联系我，微信 {WECHAT}。", dict(FIELDS, phone=None, wechat=WECHAT.upper())),
], ids=["order-number", "partial-wechat", "case-changed"])
def test_order_or_partial_or_changed_identifier_is_not_a_contact(db, message, fields):
    vip = Mock()
    assert not capture_request(db, vip, message, fields).lead_captured
    vip.report.assert_not_called()


def test_duplicate_json_keys_are_rejected_and_valid_retry_can_recover(db):
    vip = Mock()
    valid = json.dumps(FIELDS)
    duplicate = valid.replace('"phone":', '"phone":null, "phone":')
    llm = FakeLLMAdapter([duplicate, valid])
    result = capture_request(db, vip, llm=llm)
    assert result.lead_captured and llm.call_count == 2
    vip.report.assert_called_once_with(result.lead_id)


def test_does_not_report_if_database_insert_fails(db):
    from sqlalchemy import event

    from shared.common.exception.base import InternalErrorException

    @event.listens_for(Lead, "before_insert", once=True)
    def reject_insert(mapper, conn, target):
        conn.exec_driver_sql("SELECT * FROM missing_test_table")

    vip = Mock()
    with pytest.raises(InternalErrorException, match="保存失败"):
        capture_request(db, vip)
    vip.report.assert_not_called()
    with Session(db) as session:
        assert session.scalar(select(Lead.id)) is None


@pytest.mark.parametrize(("title", "fact"), [
    ("报名流程是怎样的？缴费后怎么安排？", "入学报到信息"),
    ("课程一般几个月能学完？学习周期多久？", "每天实际能投入多久"),
    ("包就业吗？", "无法承诺录用"),
])
def test_faq_addresses_enrollment_employment_and_study(title, fact):
    faq = FaqAnswers.local()
    reply = faq.answer(title)
    assert fact in reply and "来源" not in reply and title not in reply


def test_faq_preserves_class_and_holiday_conditions():
    answer = FaqAnswers.local().answer("老师几点在线？辅导时间是几点到几点？")
    assert "每周六天" in answer and "节假日" in answer and "核实您所在班级的当期排班" in answer


def test_faq_without_evidence_declines_without_a_source():
    reply = FaqAnswers.local().answer("宿舍床位如何分配？")
    assert "请联系工作人员核实" in reply and "联系方式" in reply and "来源" not in reply


@pytest.mark.parametrize("position", ["后端开发", None])
def test_explicit_learning_goal_corrects_missing_or_misplaced_model_field(db, position):
    fields = dict(FIELDS, intentSubject=None, intentPosition=position)
    message = f"我同意老师联系我，电话 {PHONE}，想学后端开发。"
    result = capture_request(db, LocalVipReport(), message, fields)
    with Session(db) as session:
        row = session.get(Lead, result.lead_id)
        assert (row.intent_subject, row.intent_position) == ("后端开发", None)


def test_both_contacts_and_all_intent_fields_saved_and_retry_via_wechat(db, capsys, caplog):
    vip = Mock()
    vip.report.return_value = True
    fields = dict(FIELDS, wechat=WECHAT, intentPosition="后端工程师", remark="晚上方便")
    message = PHONE_TURN + f"我的微信是 {WECHAT}，目标是后端工程师，晚上方便。"
    first = capture_request(db, vip, message, fields)
    retry = capture_request(db, vip, f"请记下我的微信 {WECHAT}。", llm=FakeLLMAdapter())
    with Session(db) as session:
        row = session.scalars(select(Lead)).one()
        assert row.id == first.lead_id == retry.lead_id
        assert row.intent_subject == fields["intentSubject"]
        assert row.intent_position == fields["intentPosition"]
        assert row.remark == fields["remark"] and row.wechat == WECHAT and row.student_id is None
    vip.report.assert_called_once_with(first.lead_id)
    output = capsys.readouterr()
    logs = output.out + output.err + caplog.text
    assert all(value not in logs for value in [message, first.reply, PHONE, WECHAT, json.dumps(fields)])


def test_explicit_contact_disclaimer_blocks_registration(db):
    vip = Mock()
    message = f"我同意老师联系我，但这个电话 {PHONE} 不是我的。"
    assert not capture_request(db, vip, message).lead_captured
    vip.report.assert_not_called()
