"""在请求边界组装学情仓储、模型适配器和应用用例。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from api.dependencies import get_llm, get_session
from contexts.learning_analytics.application.get_analytics import GetAnalytics
from contexts.learning_analytics.infrastructure.attribution import LLMAttribution
from contexts.learning_analytics.infrastructure.cache import ReasonCache
from contexts.learning_analytics.infrastructure.repository import AnalyticsRepo
from shared.infrastructure.llm.port import LLMPort

#: 归因缓存必须跨请求复用，否则每个请求新建缓存不会产生任何命中。
_reason_cache = ReasonCache()


def get_service(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_llm)],
) -> GetAnalytics:
    """为每个请求创建独立用例。

    数据库 Session 和 LLM 都由组长维护的公共依赖注入，学情模块不自行创建
    连接或模型客户端。依赖替换后，接口测试可以完全离线运行。
    """
    return GetAnalytics(
        store=AnalyticsRepo(session),
        reasoner=LLMAttribution(llm, _reason_cache),
    )
