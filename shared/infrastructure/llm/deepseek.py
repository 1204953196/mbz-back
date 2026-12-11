"""DeepSeekAdapter：真实 LLM 适配器（OpenAI 兼容 /chat/completions）。

只允许 shared 层引用；context 层必须经 LLMPort 使用。
密钥只从环境变量读，禁止硬编码、禁止进日志。
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import httpx

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.call_budget import reserve_deepseek_call
from shared.infrastructure.llm.port import LLMResult
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class DeepSeekAdapter:
    """DeepSeek 适配器。"""

    def __init__(
        self, settings: Settings | None = None, *, client: httpx.Client | None = None,
        thinking: bool | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._thinking = thinking
        self._client = client or httpx.Client(timeout=self._settings.llm_timeout)
        self._owns_client = client is None

    def _reserve_request(self) -> dict[str, str]:
        api_key = self._settings.deepseek_api_key
        if not api_key:
            raise LLMUnavailableException("未配置 DEEPSEEK_API_KEY，无法调用大模型")
        reserve_deepseek_call(self._settings.deepseek_usage_file, self._settings.deepseek_call_limit)
        return {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }

    def _payload(
        self,
        messages: list[dict],
        temperature: float,
        max_tokens: int | None,
        response_format: str | None,
        stream: bool,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._settings.llm_model,
            "messages": messages,
            "temperature": temperature,
            "stream": stream,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens
        if response_format:
            payload["response_format"] = {"type": response_format}
        if self._thinking is not None:
            payload["thinking"] = {"type": "enabled" if self._thinking else "disabled"}
        return payload

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: str | None = None,
    ) -> LLMResult:
        payload = self._payload(messages, temperature, max_tokens, response_format, stream=False)
        try:
            response = self._client.post(
                f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions",
                headers=self._reserve_request(),
                json=payload,
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            logger.error("event=llm_request_failed", provider="deepseek",
                         error_type=type(exc).__name__, upstream_status=status)
            raise LLMUnavailableException("大模型服务调用失败，请稍后重试") from exc
        try:
            data = response.json()
            choice = data["choices"][0]
            usage = data.get("usage") or {}
            return LLMResult(
                content=choice["message"].get("content") or "",
                model=data.get("model") or self._settings.llm_model,
                prompt_tokens=int(usage.get("prompt_tokens") or 0),
                completion_tokens=int(usage.get("completion_tokens") or 0),
                total_tokens=int(usage.get("total_tokens") or 0),
                finish_reason=choice.get("finish_reason"),
                raw=data,
            )
        except (ValueError, TypeError, KeyError, IndexError, AttributeError) as exc:
            logger.error("event=llm_response_invalid", provider="deepseek", error_type=type(exc).__name__)
            raise LLMUnavailableException("大模型服务返回了无法解析的响应，请稍后重试") from exc

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        payload = self._payload(messages, temperature, None, None, stream=True)
        try:
            with self._client.stream(
                "POST",
                f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions",
                headers=self._reserve_request(),
                json=payload,
            ) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        import json

                        chunk = json.loads(data)
                    except ValueError:  # pragma: no cover - 上游异常流
                        continue
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    piece = delta.get("content")
                    if piece:
                        yield piece
        except httpx.HTTPError as exc:
            logger.error("event=llm_stream_failed", provider="deepseek", error_type=type(exc).__name__)
            raise LLMUnavailableException("大模型服务调用失败，请稍后重试") from exc

    def close(self) -> None:
        """关闭自建客户端。"""
        if self._owns_client:
            self._client.close()
