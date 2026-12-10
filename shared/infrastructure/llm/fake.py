"""FakeLLMAdapter：离线假实现，全员测试的命根子。

- 可预设响应序列，按调用顺序依次返回
- 预设耗尽后回落到 default_response
- stream 逐字符回放
- 记录全部调用，便于断言
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from shared.infrastructure.llm.port import LLMResult


class FakeLLMAdapter:
    """可编程的假 LLM。"""

    def __init__(
        self,
        responses: list[str] | None = None,
        *,
        default_response: str = "{}",
        model: str = "fake-model",
        chunk_size: int = 1,
    ) -> None:
        self._responses: list[str] = list(responses or [])
        self._default_response = default_response
        self._model = model
        self._chunk_size = max(1, chunk_size)
        self.calls: list[dict[str, Any]] = []

    # --- 测试辅助 ---
    def set_responses(self, responses: list[str]) -> None:
        """重置预设响应序列。"""
        self._responses = list(responses)

    def append_response(self, response: str) -> None:
        """追加一条预设响应。"""
        self._responses.append(response)

    @property
    def call_count(self) -> int:
        """已调用次数。"""
        return len(self.calls)

    @property
    def last_messages(self) -> list[dict] | None:
        """最后一次调用的 messages。"""
        return self.calls[-1]["messages"] if self.calls else None

    def _next_content(self) -> str:
        if self._responses:
            return self._responses.pop(0)
        return self._default_response

    # --- LLMPort 实现 ---
    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: str | None = None,
    ) -> LLMResult:
        self.calls.append(
            {
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": response_format,
            }
        )
        content = self._next_content()
        return LLMResult(
            content=content,
            model=self._model,
            prompt_tokens=len(content) // 4,
            completion_tokens=len(content) // 4,
            total_tokens=len(content) // 2,
            finish_reason="stop",
            raw={"fake": True},
        )

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        self.calls.append({"messages": messages, "temperature": temperature, "stream": True})
        content = self._next_content()
        for start in range(0, len(content), self._chunk_size):
            yield content[start : start + self._chunk_size]
