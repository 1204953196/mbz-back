"""DeepSeekAdapter 的重试与错误映射测试（httpx.MockTransport，不联网）。"""

from __future__ import annotations

import json

import httpx
import pytest

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.deepseek import DeepSeekAdapter

MESSAGES = [{"role": "user", "content": "hi"}]


def _settings(**overrides) -> Settings:
    base = {
        "deepseek_api_key": "test-key",
        "deepseek_base_url": "https://stub.local",
        "llm_model": "deepseek-chat",
        "llm_max_retries": 1,
    }
    base.update(overrides)
    return Settings(**base)


def _ok_payload() -> dict:
    return {
        "model": "deepseek-chat",
        "choices": [{"message": {"content": '{"answer": "ok"}'}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 3, "completion_tokens": 2, "total_tokens": 5},
    }


def _adapter(handler, **overrides) -> DeepSeekAdapter:
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return DeepSeekAdapter(_settings(**overrides), client=client)


def test_retries_once_after_transport_error(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("boom", request=request)
        return httpx.Response(200, json=_ok_payload())

    result = _adapter(handler).chat(MESSAGES)
    assert result.content == '{"answer": "ok"}'
    assert result.total_tokens == 5
    assert len(calls) == 2


def test_retries_once_on_429(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"error": {"message": "rate limited"}})
        return httpx.Response(200, json=_ok_payload())

    result = _adapter(handler).chat(MESSAGES)
    assert result.content == '{"answer": "ok"}'
    assert len(calls) == 2


def test_401_is_not_retried_and_says_key_invalid(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(401, json={"error": {"message": "invalid api key"}})

    with pytest.raises(LLMUnavailableException) as excinfo:
        _adapter(handler).chat(MESSAGES)
    assert excinfo.value.code == 50001
    assert "密钥" in excinfo.value.message
    assert len(calls) == 1


def test_402_says_balance_insufficient(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(402, json={"error": {"message": "insufficient balance"}})

    with pytest.raises(LLMUnavailableException) as excinfo:
        _adapter(handler).chat(MESSAGES)
    assert "额度" in excinfo.value.message


def test_persistent_transport_error_raises_after_all_attempts(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ConnectError("network down", request=request)

    with pytest.raises(LLMUnavailableException) as excinfo:
        _adapter(handler).chat(MESSAGES)
    assert "连接失败" in excinfo.value.message
    assert len(calls) == 2


def test_missing_api_key_fails_before_network():
    adapter = DeepSeekAdapter(_settings(deepseek_api_key=None))
    with pytest.raises(LLMUnavailableException) as excinfo:
        adapter.chat(MESSAGES)
    assert "DEEPSEEK_API_KEY" in excinfo.value.message


def test_stream_yields_deltas_until_done():
    body = (
        "data: "
        + json.dumps({"choices": [{"delta": {"content": "你"}}]}, ensure_ascii=False)
        + "\n\ndata: "
        + json.dumps({"choices": [{"delta": {"content": "好"}}]}, ensure_ascii=False)
        + "\n\ndata: [DONE]\n\n"
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    assert "".join(_adapter(handler).stream(MESSAGES)) == "你好"


def test_stream_retries_when_nothing_emitted(monkeypatch):
    monkeypatch.setattr("shared.infrastructure.llm.deepseek.time.sleep", lambda _s: None)
    calls: list[int] = []
    body = (
        "data: " + json.dumps({"choices": [{"delta": {"content": "ok"}}]}) + "\n\ndata: [DONE]\n\n"
    ).encode("utf-8")

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"message": "overloaded"}})
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    assert "".join(_adapter(handler).stream(MESSAGES)) == "ok"
    assert len(calls) == 2
