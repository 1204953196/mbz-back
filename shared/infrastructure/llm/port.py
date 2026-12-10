"""LLM 端口：所有 LLM 调用的唯一入口（01 文档 §6.1）。

禁止在 context 里 import openai / langchain / 任何 SDK；
生产用 DeepSeekAdapter，测试用 FakeLLMAdapter（测试中禁止真实调用 LLM）。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from shared.common.exception.base import LLMInvalidOutputException
from shared.common.util.json_util import try_parse_json
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class LLMResult(BaseModel):
    """LLM 一次调用的结果：正文 + token 用量。"""

    content: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    finish_reason: str | None = None
    raw: dict[str, Any] = Field(default_factory=dict, repr=False)


@runtime_checkable
class LLMPort(Protocol):
    """LLM 端口协议。"""

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: str | None = None,
    ) -> LLMResult:
        """非流式对话。messages 形如 [{"role": "user", "content": "..."}]。"""
        ...

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        """流式对话，逐段 yield 文本增量。"""
        ...


def request_json(
    llm: LLMPort,
    messages: list[dict],
    *,
    temperature: float = 0.7,
    max_tokens: int | None = None,
    response_format: str | None = None,
    required_keys: list[str] | None = None,
) -> dict[str, Any] | None:
    """请求结构化 JSON 并做统一解析/重试（01 文档 §6.2）。

    流程：
    1. 调 LLM -> 尝试解析 JSON；解析失败或缺字段 -> 重试 1 次（降温度 + 强调只输出 JSON）
    2. 仍失败 -> 记结构化日志 event=llm_parse_failed 并返回 None
    3. 调用方负责丢弃该题/该条结果，**不让整个流程失败**

    返回 None 表示"不可用"，绝不抛给用户。
    """
    attempts = 2
    for attempt in range(1, attempts + 1):
        result = llm.chat(
            messages,
            temperature=temperature if attempt == 1 else max(0.0, temperature - 0.3),
            max_tokens=max_tokens,
            response_format=response_format,
        )
        parsed = try_parse_json(result.content)
        if isinstance(parsed, dict):
            missing = [key for key in (required_keys or []) if key not in parsed]
            if not missing:
                return parsed
            logger.warning(
                "event=llm_parse_failed",
                attempt=attempt,
                reason="missing_keys",
                missing_keys=missing,
                content_length=len(result.content),
                total_tokens=result.total_tokens,
            )
        else:
            logger.warning(
                "event=llm_parse_failed",
                attempt=attempt,
                reason="not_json",
                content_length=len(result.content),
                total_tokens=result.total_tokens,
            )
    return None


def parse_json_or_raise(text: str, *, error_message: str | None = None) -> Any:
    """严格解析 JSON，失败抛 LLMInvalidOutputException（仅内部使用）。"""
    parsed = try_parse_json(text)
    if parsed is None:
        raise LLMInvalidOutputException(error_message or "大模型输出解析失败")
    return parsed
