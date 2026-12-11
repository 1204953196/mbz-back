"""并发工作进程、失败重试和流式请求共用同一份 DeepSeek 额度。"""

from concurrent.futures import ProcessPoolExecutor
from itertools import repeat

import httpx
import pytest
from pydantic import ValidationError

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import Settings
from shared.infrastructure.llm.call_budget import DeepSeekBudgetExhausted, reserve_deepseek_call
from shared.infrastructure.llm.deepseek import DeepSeekAdapter
from shared.infrastructure.llm.port import request_json


def claim(path):
    try:
        reserve_deepseek_call(path, 3)
        return True
    except DeepSeekBudgetExhausted:
        return False


def test_multiple_workers_cannot_overspend(tmp_path):
    ledger = tmp_path / "calls"
    with ProcessPoolExecutor(3) as pool:
        assert sum(pool.map(claim, repeat(ledger, 8))) == 3
    assert ledger.stat().st_size == 3
    assert not claim(ledger)


def test_transport_failure_json_retry_and_stream_share_limit(tmp_path):
    path = tmp_path / "calls"
    conf = Settings(deepseek_api_key="test", deepseek_call_limit=3, deepseek_usage_file=path)
    replies = iter([
        httpx.Response(503),
        httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]}),
        httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}),
    ])
    with httpx.Client(transport=httpx.MockTransport(lambda _: next(replies))) as client:
        model = DeepSeekAdapter(conf, client=client)
        with pytest.raises(LLMUnavailableException):
            list(model.stream([]))
        assert request_json(model, []) == {}
        with pytest.raises(DeepSeekBudgetExhausted):
            list(DeepSeekAdapter(conf, client=client).stream([]))
    assert path.stat().st_size == 3
    with pytest.raises(ValidationError):
        Settings(deepseek_call_limit=2_000_001)


def test_counter_error_prevents_dispatch(tmp_path):
    with pytest.raises(LLMUnavailableException):
        reserve_deepseek_call(tmp_path, 3)
