"""DeepSeekAdapter：真实 LLM 适配器（OpenAI 兼容 /chat/completions）。

只允许 shared 层引用；context 层必须经 LLMPort 使用。
密钥只从环境变量读，禁止硬编码、禁止进日志。
"""

from __future__ import annotations

from collections.abc import Iterator
from time import sleep
from typing import Any

import httpx

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.port import LLMResult
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


class DeepSeekAdapter:
    """DeepSeek 适配器。"""

    def __init__(self, settings: Settings | None = None, *, client: httpx.Client | None = None) -> None:
        self._settings = settings or get_settings()
        self._client = client or httpx.Client(timeout=self._settings.llm_timeout)
        self._owns_client = client is None

    @property
    def _headers(self) -> dict[str, str]:
        api_key = self._settings.deepseek_api_key
        if not api_key:
            raise LLMUnavailableException("未配置 DEEPSEEK_API_KEY，无法调用大模型")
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
        attempts = max(0, self._settings.llm_max_retries) + 1
        response: httpx.Response | None = None
        for attempt in range(attempts):
            try:
                response = self._client.post(
                    f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions",
                    headers=self._headers,
                    json=payload,
                )
                response.raise_for_status()
                break
            except httpx.HTTPError as exc:
                if attempt + 1 >= attempts:
                    logger.error(
                        "event=llm_request_failed", provider="deepseek", error_type=type(exc).__name__
                    )
                    raise LLMUnavailableException("大模型服务调用失败，请稍后重试") from exc
                # 1s -> 2s 指数退避；只重试传输/5xx，不无限重放。
                sleep(2 ** attempt)
        if response is None:  # pragma: no cover - attempts 至少为 1
            raise LLMUnavailableException("大模型服务调用失败，请稍后重试")
        try:
            data = response.json()
        except ValueError as exc:
            logger.error("event=llm_invalid_json", provider="deepseek")
            raise LLMUnavailableException("大模型服务返回了无效响应，请稍后重试") from exc
        if not isinstance(data, dict):
            logger.error("event=llm_invalid_payload", provider="deepseek")
            raise LLMUnavailableException("大模型服务返回了无效响应，请稍后重试")
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        content = message.get("content") or ""
        return LLMResult(
            content=content,
            model=data.get("model") or self._settings.llm_model,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            total_tokens=int(usage.get("total_tokens") or 0),
            finish_reason=choice.get("finish_reason"),
            raw=data,
        )

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        payload = self._payload(messages, temperature, None, None, stream=True)
        try:
            with self._client.stream(
                "POST",
                f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions",
                headers=self._headers,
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
