"""显式启用时向 DeepSeek 发出真实请求，通过两个营销入口逐题核对。"""

import json
import os
import re
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from shared.infrastructure.config import get_settings
from shared.infrastructure.llm.deepseek import DeepSeekAdapter
from shared.infrastructure.llm.factory import close_llm_cache

FIXTURES = Path(__file__).with_name("fixtures")


@pytest.fixture(scope="module")
def available_account():
    settings = get_settings()
    assert settings.deepseek_api_key
    assert settings.deepseek_base_url.rstrip("/") in {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
    response = httpx.get(
        "https://api.deepseek.com/user/balance",
        headers={"Authorization": f"Bearer {settings.deepseek_api_key}"}, timeout=settings.llm_timeout,
    )
    response.raise_for_status()
    assert response.json().get("is_available") is True, "DeepSeek 账户无可用余额，未开始付费复验"


@pytest.mark.skipif(os.getenv("RUN_SALES_LIVE") != "1", reason="设置 RUN_SALES_LIVE=1 才会调用付费接口")
def test_real_model_answers_student_paraphrases(available_account, sales_db, monkeypatch, app_factory):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("COURSE_API_MODE", "local")
    get_settings.cache_clear()
    questions = json.loads((FIXTURES / "student_faq_paraphrases.json").read_text(encoding="utf-8"))
    facts = json.loads((FIXTURES / "student_faq_expectations.json").read_text(encoding="utf-8"))
    assert questions.keys() == facts.keys()
    calls = []
    real_chat = DeepSeekAdapter.chat

    def observe(self, *args, **kwargs):
        result = real_chat(self, *args, **kwargs)
        calls.append(result)
        return result

    monkeypatch.setattr(DeepSeekAdapter, "chat", observe)
    errors = []
    faq = FaqAnswers.local()
    try:
        with TestClient(app_factory()) as client:
            for title, question in questions.items():
                calls.clear()
                response = client.post("/api/v1/sales/chat", json={
                    "conversationId": f"conv_{uuid4().hex[:12]}", "message": question,
                })
                response.raise_for_status()
                payload = response.json()
                assert payload["code"] == 0
                reply = payload["data"]["reply"]
                if not calls and "暂时连接失败" in reply:
                    pytest.fail("真实模型服务不可用，已停止该入口的剩余请求")
                missing = [fact for fact in facts[title] if not re.search(fact, reply)]
                if not calls or not any(call.model and call.total_tokens for call in calls):
                    errors.append(f"{title} 缺少真实模型回执")
                if reply != faq.answer(title) or "来源" in reply or missing:
                    errors.append(f"{title} 正文或事实不符 {missing!r}\n{reply}")
    finally:
        close_llm_cache()
        get_settings.cache_clear()
    assert not errors, "\n".join(errors)
