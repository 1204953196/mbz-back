"""LLM 工厂：按配置分派 provider。"""

from __future__ import annotations

import os
from functools import lru_cache

from shared.infrastructure.config import Settings, get_settings
from shared.infrastructure.llm.deepseek import DeepSeekAdapter
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMPort

#: 支持的 provider
SUPPORTED_PROVIDERS = ("fake", "deepseek")

#: 已创建的 DeepSeek 适配器（用于关闭时释放底层连接池）
_ADAPTERS: list[DeepSeekAdapter] = []


@lru_cache(maxsize=4)
def _cached_deepseek_adapter(
    model: str, base_url: str, timeout: float, thinking: bool | None = None,
) -> DeepSeekAdapter:
    """按模型、接口地址、超时和思考模式缓存 DeepSeek 适配器。

    必须缓存的原因：DeepSeekAdapter 自建 httpx.Client，若每个请求新建一个，
    连接池与文件句柄会随请求数线性增长，生产长跑必然耗尽。
    Fake 实现不缓存，保证各次调用与测试之间互不干扰。
    """
    conf = get_settings().model_copy(
        update={"llm_model": model, "deepseek_base_url": base_url, "llm_timeout": timeout}
    )
    adapter = DeepSeekAdapter(conf, thinking=thinking)
    _ADAPTERS.append(adapter)
    return adapter


def get_llm(
    settings: Settings | None = None, *, provider: str | None = None, thinking: bool | None = None,
) -> LLMPort:
    """按 provider 返回 LLM 实现（配置切换生效）。

    provider 取值：fake（默认，离线）/ deepseek（真实调用）。

    未显式传 settings / provider 时走进程级单例（复用 HTTP 连接池）；
    显式传参时返回新实例（测试隔离用）。
    """
    conf = settings or get_settings()
    chosen = (provider or conf.llm_provider or "fake").strip().lower()
    if chosen == "fake":
        return FakeLLMAdapter()
    if chosen == "deepseek":
        if thinking is None:
            flag = os.getenv("LLM_THINKING", "").strip().lower()
            if flag in {"1", "true", "yes", "on"}:
                thinking = True
            elif flag in {"0", "false", "no", "off"} or conf.llm_model.lower().startswith("deepseek"):
                thinking = False
        if settings is None and provider is None:
            return _cached_deepseek_adapter(
                conf.llm_model, conf.deepseek_base_url, conf.llm_timeout, thinking
            )
        return DeepSeekAdapter(conf, thinking=thinking)
    raise ValueError(f"未知的 LLM provider: {chosen}")


def close_llm_cache() -> None:
    """关闭并清空缓存的适配器（应用关闭时调用，释放连接池）。"""
    for adapter in _ADAPTERS:
        adapter.close()
    _ADAPTERS.clear()
    _cached_deepseek_adapter.cache_clear()
