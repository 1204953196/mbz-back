"""LLM 工厂：按配置分派 provider。"""

from __future__ import annotations

from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.deepseek import DeepSeekAdapter
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMPort


def get_llm(settings: Settings | None = None, *, provider: str | None = None) -> LLMPort:
    """按 provider 返回 LLM 实现（配置切换生效）。

    provider 取值：fake（默认，离线）/ deepseek（真实调用）。
    """
    conf = settings or get_settings()
    chosen = (provider or conf.llm_provider or "fake").strip().lower()
    if chosen == "fake":
        return FakeLLMAdapter()
    if chosen == "deepseek":
        return DeepSeekAdapter(conf)
    raise ValueError(f"未知的 LLM provider: {chosen}")
