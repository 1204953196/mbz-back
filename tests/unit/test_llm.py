"""LLM 端口 / Fake 实现 / 解析重试单测（01 文档 §6）。"""

from __future__ import annotations

from shared.common.exception.base import LLMInvalidOutputException
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult, parse_json_or_raise, request_json


def test_fake_returns_preset_responses_in_order():
    llm = FakeLLMAdapter(['{"a": 1}', '{"b": 2}'])
    assert llm.chat([]).content == '{"a": 1}'
    assert llm.chat([]).content == '{"b": 2}'
    assert llm.call_count == 2


def test_fake_falls_back_to_default_response():
    llm = FakeLLMAdapter([], default_response="{}")
    assert llm.chat([]).content == "{}"


def test_fake_stream_replays_characters():
    llm = FakeLLMAdapter(["abc"])
    assert list(llm.stream([])) == ["a", "b", "c"]


def test_fake_records_calls():
    llm = FakeLLMAdapter(["ok"])
    llm.chat([{"role": "user", "content": "hi"}], temperature=0.2)
    assert llm.last_messages == [{"role": "user", "content": "hi"}]
    assert llm.calls[0]["temperature"] == 0.2


def test_llm_result_has_token_usage():
    result = LLMResult(content="hello", prompt_tokens=3, completion_tokens=2, total_tokens=5)
    assert result.total_tokens == 5


def test_request_json_parses_successfully():
    llm = FakeLLMAdapter(['{"items": [1]}'])
    assert request_json(llm, []) == {"items": [1]}
    assert llm.call_count == 1


def test_request_json_retries_once_then_gives_up():
    """解析失败重试 1 次后返回 None，不抛异常、不让流程失败。"""
    llm = FakeLLMAdapter(["not json", "still not json"])
    assert request_json(llm, []) is None
    assert llm.call_count == 2


def test_request_json_recovers_on_retry():
    llm = FakeLLMAdapter(["broken", '{"ok": true}'])
    assert request_json(llm, []) == {"ok": True}
    assert llm.call_count == 2


def test_request_json_checks_required_keys():
    llm = FakeLLMAdapter(['{"a": 1}', '{"a": 1}'])
    assert request_json(llm, [], required_keys=["b"]) is None


def test_parse_json_or_raise():
    assert parse_json_or_raise('{"a": 1}') == {"a": 1}
    try:
        parse_json_or_raise("bad")
    except LLMInvalidOutputException as exc:
        assert exc.code == 50002
        assert exc.http_status == 500
    else:  # pragma: no cover
        raise AssertionError("应当抛出 LLMInvalidOutputException")


def test_factory_dispatches_by_provider():
    settings = Settings(llm_provider="fake")
    assert isinstance(get_llm(settings), FakeLLMAdapter)
    with pytest.raises(ValueError):
        get_llm(Settings(llm_provider="unknown-provider"))


import pytest  # noqa: E402  —— 置于文件末尾以避免与上方 import 顺序冲突
