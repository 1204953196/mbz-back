"""用真实 DeepSeek 适配器构造 HTTP 请求，仅替换供应商侧的网络传输。"""

import json
import re
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from contexts.sales_assistant.infrastructure.customer_questions import UNSUPPORTED
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.faq_corpus import STUDENT_SOURCE
from scripts.sales_assistant import create_app as standalone_app
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.models import SalesMessage
from shared.infrastructure.llm.factory import close_llm_cache

SCHEDULE = "我时间不固定（在职/实习），能学吗？"
HOURS = "老师几点在线？辅导时间是几点到几点？"


@pytest.fixture
def provider(monkeypatch, tmp_path):
    monkeypatch.setenv("DEEPSEEK_USAGE_FILE", str(tmp_path / "calls"))
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_MODEL", "deepseek-flash")
    monkeypatch.setenv("LLM_MAX_RETRIES", "1")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", "https://provider.test")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "local-test-only")
    close_llm_cache()
    get_settings.cache_clear()
    exchange = Mock()

    def respond(transport, request):
        assert str(request.url) == "https://provider.test/chat/completions"
        assert request.method == "POST"
        assert request.headers["Authorization"] == "Bearer local-test-only"
        payload = json.loads(request.content)
        assert payload["model"] == "deepseek-flash"
        assert payload["thinking"] == {"type": "disabled"}
        assert payload["response_format"] == {"type": "json_object"}
        result = exchange(json.loads(payload["messages"][-1]["content"]))
        if isinstance(result, httpx.Response):
            return result
        if isinstance(result, int):
            return httpx.Response(result)
        return httpx.Response(200, json={"choices": [{"message": {"content": result}}]})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", respond)
    try:
        yield exchange
    finally:
        close_llm_cache()
        get_settings.cache_clear()


def ask(client, conversation, question):
    result = client.post("/api/v1/sales/chat", json={"conversationId": conversation, "message": question})
    assert result.status_code == 200
    body = result.json()
    assert body["code"] == 0 and body["data"]["sessionId"] == conversation
    return body["data"]


def test_named_course_and_followup_use_catalog_without_spending_calls(sales_db, provider):
    from scripts.seed_data import prepare_sales_catalog

    with Session(sales_db) as db:
        prepare_sales_catalog(db)
    with TestClient(standalone_app()) as client:
        cid = f"conv_{uuid4().hex[:12]}"
        known = ask(client, cid, "Transformer热身赛这门课多长时间？")
        assert "88 分钟" in known["reply"] and len(known["courses"]) == 1
        followup = ask(client, cid, "这门课主要讲什么？")
        assert followup["courses"] == known["courses"]
        unknown = ask(client, cid, "《MYSQL技术》这门课多长时间？")
        assert "时长待确认" in unknown["reply"] and unknown["courses"][0]["durationMinutes"] is None
        missing = ask(client, cid, "《不存在的测试课程》这门课多长时间？")
        assert "没有找到" in missing["reply"] and not missing["courses"]
    provider.assert_not_called()


def test_model_cannot_turn_shift_scheduling_into_a_form_or_general_vip_pitch(sales_db, provider):
    hours_form = "每天要学几个小时？学习时间怎么填？"
    exam = "考研还是就业？一边考研一边学可以吗？"
    general = "你们的学习模式是什么？有哪些教学服务？"
    provider.side_effect = [
        json.dumps({"route": [hours_form, HOURS]}),
        json.dumps({"route": [exam, general, hours_form]}),
    ]
    with TestClient(standalone_app()) as client:
        cid = f"conv_{uuid4().hex[:12]}"
        first = ask(client, cid, "星期天下午肯定有人答疑吗？我倒班，轮休时能看课吗？")
        local = FaqAnswers.local()
        assert first["reply"] == local.answer(HOURS) + "\n\n" + local.answer(SCHEDULE)
        assert "核实" in first["reply"]
        other = ask(client, cid, "我准备考研又想学技术，备考时辅导怎么安排？")
        assert other["reply"] == FaqAnswers.local().answer(exam)


def test_singleton_action_arrays(sales_db, provider, app_factory):
    actions = ["clarify", "catalog", "order"]
    provider.side_effect = [json.dumps({"route": [v]}) for v in actions]
    with TestClient(app_factory()) as client:
        cid = f"conv_{uuid4().hex[:12]}"
        assert "哪项安排" in ask(client, cid, "我没说明白，是指哪一项来着")["reply"]
        catalog = ask(client, cid, "有什么方向供我挑一挑")["reply"]
        assert "目录" in catalog and "大模型算法开发岗" in catalog and "未列名" not in catalog
        order = ask(client, cid, "查询我那笔实付款")["reply"]
        assert "订单页面" in order
        assert ask(client, cid, "再说一遍")["reply"] == order
    assert provider.call_count == len(actions)


def test_mixed_faq_and_published_document_preserve_sources_until_withdrawn(
    sales_db, provider, app_factory, monkeypatch,
):
    retrieval = Mock()
    retrieval.search.return_value = [{
        "score": 0.94, "text": "根据资料说，校区寄存柜可在前台预约。",
        "metadata": {"documentId": "kbd_locker", "headingPath": "接待", "title": "校区寄存柜"},
    }]
    monkeypatch.setattr("contexts.sales_assistant.interface.dependencies.get_kb_retrieval", lambda: retrieval)
    invoice = "可以开发票吗？"

    def pick_items(data):
        numbers = {item["标题"]: item["编号"] for item in data["资料"]}
        return json.dumps({"route": [numbers[invoice], numbers["校区寄存柜"]]})

    provider.side_effect = pick_items
    with TestClient(app_factory()) as client:
        cid = f"conv_{uuid4().hex[:12]}"
        reply = ask(client, cid, "能开票吗？怎么预约校区寄存柜？")["reply"]
        assert reply == FaqAnswers.local().answer(invoice) + "\n\n校区寄存柜可在前台预约。"
        retrieval.search.assert_called_once()
        with Session(sales_db) as db:
            saved = db.scalars(select(SalesMessage).where(
                SalesMessage.conversation_id == cid, SalesMessage.role == "assistant",
            )).one()
            assert [item["sourceType"] for item in saved.sources] == ["faq", "kb"]
            assert saved.sources[0]["title"] == invoice
            assert saved.sources[1]["documentId"] == "kbd_locker"
        assert ask(client, cid, "再说一遍")["reply"] == reply
        retrieval.search.return_value = []
        assert ask(client, cid, "再说一遍")["reply"] == UNSUPPORTED
        provider.assert_called_once()


def test_numbered_routes_preserve_provenance_and_remove_overlapping_answers(sales_db, provider):
    wanted = ["课程涉及哪些内容？学习范围是什么？", "学这个偏理论还是实战？"]

    def select_entries(data):
        indices = [item["编号"] for item in data["资料"] if item["标题"] in wanted]
        return json.dumps({"route": indices})

    provider.side_effect = select_entries
    with TestClient(standalone_app()) as client:
        data = ask(client, f"conv_{uuid4().hex[:12]}", "能说说学习的范围和项目产出吗")
    assert data["reply"] == FaqAnswers.local().answer(wanted[0])


def test_time_questions_distinguish_study_from_employment(sales_db, provider):
    graduate = "学到什么程度算毕业？什么时候能就业？"
    duration = "课程一般几个月能学完？学习周期多久？"
    provider.return_value = json.dumps({"route": [graduate, duration]}, ensure_ascii=False)
    with TestClient(standalone_app()) as client:
        cid = f"conv_{uuid4().hex[:12]}"
        assert "哪项安排" in ask(client, cid, "那究竟是几号呢？")["reply"]
        provider.assert_not_called()
        local = FaqAnswers.local()
        assert ask(client, cid, "如何达到毕业要求，能预计哪天入职吗？")["reply"] == local.answer(graduate)
        both = ask(client, cid, "课程能学多久，入职之前要怎么才能毕业？")["reply"]
        assert both == local.answer(graduate) + "\n\n" + local.answer(duration)


def test_configured_provider_handles_compound_questions_and_followups(sales_db, provider, app_factory):
    conversation = f"conv_{uuid4().hex[:12]}"
    question = "白天我得打卡，十点下班以后还能学、还能找人解答吗？我的微信是 demo_question."
    provider.side_effect = [
        json.dumps({"route": [SCHEDULE, HOURS, HOURS]}, ensure_ascii=False),
        json.dumps({"route": [HOURS], "needs_confirmation": True}, ensure_ascii=False),
        json.dumps({"route": "unsupported"}),
    ]
    local = FaqAnswers.local()
    with TestClient(app_factory()) as client:
        first = ask(client, conversation, question)
        assert first["reply"] == local.answer(SCHEDULE) + "\n\n" + local.answer(HOURS)
        assert ask(client, conversation, "再说一遍")["reply"] == first["reply"]
        second = ask(client, conversation, "那这个周日也一样吗？")
        assert second["reply"] == local.answer(HOURS) and second["reply"].count("核实") == 1
        assert first["leadCaptured"] is False and second["leadCaptured"] is False
        other = ask(client, f"conv_{uuid4().hex[:12]}", "那这个周日也一样吗？")
        assert other["reply"] == UNSUPPORTED
        assert ask(client, conversation, "需要自己买书吗？")["reply"].startswith("无需另行购买教材")
    assert provider.call_count == 3
    original, followup, unrelated = [call.args[0] for call in provider.call_args_list]
    assert "demo_question" not in original["本轮"]
    assert followup["上轮"]["lastFaqTitles"] == [SCHEDULE, HOURS]
    assert followup["上轮"]["lastFaqQuestion"] == original["本轮"]
    assert "lastFaqTitles" not in unrelated["上轮"]
    with Session(sales_db) as session:
        record = session.scalars(select(SalesMessage).where(
            SalesMessage.conversation_id == conversation, SalesMessage.message == first["reply"],
        )).first()
        assert record.sources == [
            {"sourceType": "faq", "title": SCHEDULE},
            {"sourceType": "faq", "title": HOURS},
        ]


def test_upstream_errors_and_unverified_titles_do_not_replace_faq(sales_db, provider, app_factory):
    provider.side_effect = [
        503, httpx.Response(200, text="unexpected upstream response"), "invalid-json", "invalid-json",
        json.dumps({"route": [HOURS, "虚构的全天免费辅导"]}, ensure_ascii=False),
        json.dumps({"route": [], "needs_confirmation": True}),
    ]
    cid = f"conv_{uuid4().hex[:12]}"
    with TestClient(app_factory()) as client:
        assert "连接失败" in ask(client, cid, "夜班下了想去找老师聊题")["reply"]
        # 非流式请求遇到 503 立即失败，下一次提问才会消费下一条模拟响应。
        provider.assert_called_once()
        assert "连接失败" in ask(client, cid, "最近夜里才有空，老师有值班时间表么")["reply"]
        assert "请补充课程名称" in ask(client, cid, "到底几点才有人在线指导我呢")["reply"]
        assert ask(client, cid, "假日期间辅导会有额外安排么")["reply"] == UNSUPPORTED
        assert ask(client, cid, "课程视频能提供英文字幕吗？")["reply"] == UNSUPPORTED
        missing = ask(client, cid, "你们线下校区有储物柜吗？")
        assert "请联系工作人员核实" in missing["reply"] and "来源" not in missing["reply"]
        assert not missing["leadCaptured"]
        assert "免费享受" in ask(client, cid, "课程有效期 24 个月是什么意思？服务多久？")["reply"]
    assert provider.call_count == 6


def test_online_mode_preserves_all_approved_student_answers(sales_db, provider, app_factory):
    provider.side_effect = AssertionError("学生原题应直接命中审核资料")
    local = FaqAnswers.local()
    titles = re.findall(r"^### (.+)$", STUDENT_SOURCE.read_text(encoding="utf-8"), re.MULTILINE)
    with TestClient(app_factory()) as client:
        for title in titles:
            expected = local.answer(title)
            for question in [title, *(part + "？" for part in title.split("？") if part)]:
                assert ask(client, f"conv_{uuid4().hex[:12]}", question)["reply"] == expected
    provider.assert_not_called()
