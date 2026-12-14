"""在请求边界组装学情仓储、模型适配器和应用用例。"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

import httpx
from fastapi import Depends, Header
from sqlalchemy.orm import Session

from api.dependencies import get_llm, get_session
from contexts.learning_analytics.application.get_analytics import GetAnalytics
from contexts.learning_analytics.infrastructure.attribution import LLMAttribution
from contexts.learning_analytics.infrastructure.cache import ReasonCache
from contexts.learning_analytics.infrastructure.catalog import (
    DEFAULT_BASE_URL,
    REQUEST_TIMEOUT_SECONDS,
    CourseCatalogClient,
    TokenIdentityCache,
)
from contexts.learning_analytics.infrastructure.repository import AnalyticsRepo
from shared.infrastructure.llm.port import LLMPort

#: 归因缓存必须跨请求复用，否则每个请求新建缓存不会产生任何命中。
_reason_cache = ReasonCache()

#: token 到学员 ID 的短期缓存，同样必须跨请求复用。
_identity_cache = TokenIdentityCache()


def get_service(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_llm)],
    course_token: Annotated[str | None, Header(alias="token")] = None,
) -> Iterator[GetAnalytics]:
    """为每个请求创建独立用例。

    数据库 Session 和 LLM 都由组长维护的公共依赖注入，学情模块不自行创建
    连接或模型客户端。依赖替换后，接口测试可以完全离线运行。

    `token` 是课程平台会话。带上它时，「已购课程 / 课件总数」直接读课程平台
    真实接口；不带时退回本地缓存，保证离线与未登录场景仍能返回空画像。
    上游客户端随请求创建并关闭，不跨请求复用连接。
    """
    reasoner = LLMAttribution(llm, _reason_cache)
    if course_token is None or not course_token.strip():
        yield GetAnalytics(store=AnalyticsRepo(session), reasoner=reasoner)
        return

    # 固定上游直连并验证 TLS，不把课程会话交给系统代理。
    with httpx.Client(
        base_url=DEFAULT_BASE_URL,
        timeout=REQUEST_TIMEOUT_SECONDS,
        trust_env=False,
    ) as client:
        catalog = CourseCatalogClient(client, course_token, _identity_cache)
        yield GetAnalytics(
            store=AnalyticsRepo(session, catalog),
            reasoner=reasoner,
        )
