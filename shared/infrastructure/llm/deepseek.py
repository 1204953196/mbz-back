"""DeepSeekAdapter：真实 LLM 适配器（OpenAI 兼容 /chat/completions）。

只允许 shared 层引用；context 层必须经 LLMPort 使用。
密钥只从环境变量读，禁止硬编码、禁止进日志。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from time import sleep
from typing import Any

import httpx

from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.call_budget import reserve_deepseek_call
from shared.infrastructure.llm.port import LLMResult
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)

#: 值得重试的上游状态码（限流 / 网关抖动）
RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})

#: 非流式 chat() 允许重试的状态码：**只有限流**。
#: 与流式口径不同是刻意的：chat() 的 5xx 直接如实失败（业务域据此回"连接失败"，
#: 不吞错也不替用户编答案）；流式因为已吐出的内容不能重放，才允许 5xx 重试。
CHAT_RETRY_STATUS = frozenset({429})

#: 每次重试的基础退避秒数（第 n 次等待 n * 该值）
BACKOFF_SECONDS = 0.4

#: 按上游状态码给出可读原因；错误码仍统一 50001（LLM_UNAVAILABLE，冻结口径）
MESSAGE_BY_STATUS: dict[int, str] = {
    400: "大模型请求参数不被接受，请检查 prompt 或 response_format",
    401: "大模型密钥无效或已过期，请检查 DEEPSEEK_API_KEY",
    402: "大模型账户额度不足，请充值后重试",
    403: "大模型拒绝了本次请求（权限或内容限制）",
    404: "大模型接口地址不正确，请检查 DEEPSEEK_BASE_URL",
    429: "大模型调用频率超限，请稍后重试",
}


def _message_for_status(status: int) -> str:
    """把上游状态码翻译成用户可读的中文原因。"""
    if status in MESSAGE_BY_STATUS:
        return MESSAGE_BY_STATUS[status]
    if status >= 500:
        return "大模型服务暂时不可用，请稍后重试"
    return "大模型服务调用失败，请稍后重试"


def _upstream_error(response: httpx.Response) -> str:
    """取上游错误描述（截断），便于日志定位；不含任何请求头。"""
    try:
        payload = response.json()
    except ValueError:
        return response.text[:200].replace("\n", " ")
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            return str(error.get("message") or error)[:200]
        if isinstance(error, str):
            return error[:200]
    return str(payload)[:200]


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

    @property
    def _endpoint(self) -> str:
        return f"{self._settings.deepseek_base_url.rstrip('/')}/chat/completions"

    @property
    def _max_attempts(self) -> int:
        """总尝试次数 = 配置的重试次数 + 1（llm_max_retries 默认 1 → 最多 2 次）。"""
        return max(1, int(self._settings.llm_max_retries) + 1)

    @staticmethod
    def _sleep(attempt: int) -> None:
        """线性退避；抽成方法便于测试替换。"""
        time.sleep(BACKOFF_SECONDS * attempt)

    def _request(self, payload: dict[str, Any]) -> httpx.Response:
        """POST /chat/completions，对网络抖动与 429/5xx 自动重试一次。

        失败时统一抛 LLMUnavailableException（50001），并按上游状态码给出可读原因，
        日志只记录状态码与上游错误描述，不打印任何请求头或密钥。
        """
        attempts = self._max_attempts
        for attempt in range(1, attempts + 1):
            try:
                response = self._client.post(
                    self._endpoint, headers=self._reserve_request(), json=payload
                )
                response.raise_for_status()
                return response
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in RETRYABLE_STATUS and attempt < attempts:
                    logger.warning(
                        "event=llm_request_retry",
                        provider="deepseek",
                        status_code=status,
                        attempt=attempt,
                    )
                    self._sleep(attempt)
                    continue
                logger.error(
                    "event=llm_request_failed",
                    provider="deepseek",
                    status_code=status,
                    attempt=attempt,
                    upstream=_upstream_error(exc.response),
                )
                raise LLMUnavailableException(_message_for_status(status)) from exc
            except httpx.TransportError as exc:
                if attempt < attempts:
                    logger.warning(
                        "event=llm_request_retry",
                        provider="deepseek",
                        error_type=type(exc).__name__,
                        attempt=attempt,
                    )
                    self._sleep(attempt)
                    continue
                logger.error(
                    "event=llm_request_failed",
                    provider="deepseek",
                    error_type=type(exc).__name__,
                    attempt=attempt,
                )
                raise LLMUnavailableException("大模型服务连接失败，请稍后重试") from exc
        # 循环必然 return 或 raise，这行只为类型收敛
        raise LLMUnavailableException("大模型服务调用失败，请稍后重试")  # pragma: no cover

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
                    headers=self._reserve_request(),
                    json=payload,
                )
                response.raise_for_status()
                break
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status in CHAT_RETRY_STATUS and attempt + 1 < attempts:
                    logger.warning(
                        "event=llm_request_retry",
                        provider="deepseek",
                        status_code=status,
                        attempt=attempt + 1,
                    )
                    # 1s -> 2s 指数退避；只重试限流，5xx 直接如实失败。
                    sleep(2 ** attempt)
                    continue
                logger.error(
                    "event=llm_request_failed",
                    provider="deepseek",
                    status_code=status,
                    attempt=attempt + 1,
                    upstream=_upstream_error(exc.response),
                )
                raise LLMUnavailableException(_message_for_status(status)) from exc
            except httpx.TransportError as exc:
                if attempt + 1 < attempts:
                    logger.warning(
                        "event=llm_request_retry",
                        provider="deepseek",
                        error_type=type(exc).__name__,
                        attempt=attempt + 1,
                    )
                    # 1s -> 2s 指数退避
                    sleep(2 ** attempt)
                    continue
                logger.error(
                    "event=llm_request_failed",
                    provider="deepseek",
                    error_type=type(exc).__name__,
                    attempt=attempt + 1,
                )
                raise LLMUnavailableException("大模型服务连接失败，请稍后重试") from exc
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
        attempts = self._max_attempts
        for attempt in range(1, attempts + 1):
            emitted = False
            try:
                with self._client.stream(
                    "POST", self._endpoint, headers=self._reserve_request(), json=payload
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
                            emitted = True
                            yield piece
                    if not emitted:
                        # 上游连上了却一个字都没吐：当作无效响应，
                        # 不能把空结果当成正常回答交出去。
                        raise LLMUnavailableException("大模型服务返回了无效响应，请稍后重试")
                return
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                # 已经吐出内容就不能重试，否则前端会收到重复片段
                if not emitted and status in RETRYABLE_STATUS and attempt < attempts:
                    logger.warning(
                        "event=llm_stream_retry",
                        provider="deepseek",
                        status_code=status,
                        attempt=attempt,
                    )
                    self._sleep(attempt)
                    continue
                logger.error(
                    "event=llm_stream_failed",
                    provider="deepseek",
                    status_code=status,
                    attempt=attempt,
                    upstream=_upstream_error(exc.response),
                )
                raise LLMUnavailableException(_message_for_status(status)) from exc
            except httpx.TransportError as exc:
                if not emitted and attempt < attempts:
                    logger.warning(
                        "event=llm_stream_retry",
                        provider="deepseek",
                        error_type=type(exc).__name__,
                        attempt=attempt,
                    )
                    self._sleep(attempt)
                    continue
                logger.error(
                    "event=llm_stream_failed",
                    provider="deepseek",
                    error_type=type(exc).__name__,
                    attempt=attempt,
                )
                raise LLMUnavailableException("大模型服务连接失败，请稍后重试") from exc

    def close(self) -> None:
        """关闭自建客户端。"""
        if self._owns_client:
            self._client.close()
