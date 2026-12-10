"""在请求边界装配营销用例，模型、会话及记忆使用团队依赖。"""

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from api.dependencies import get_llm, get_memory, get_session
from contexts.sales_assistant.application.chat import SalesChat
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from contexts.sales_assistant.infrastructure.course_api import LocalCourseApiAdapter
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.lead_capture import LeadCapture
from contexts.sales_assistant.infrastructure.lead_repository import LeadRepository, LocalVipReport
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.memory.port import MemoryPort


@lru_cache(maxsize=8)
def _local_courses(engine: Engine) -> CourseApiPort:
    return LocalCourseApiAdapter(sessionmaker(bind=engine))


def get_courses(session: Annotated[Session, Depends(get_session)]) -> CourseApiPort:
    return _local_courses(session.get_bind().engine)


def get_sales_chat(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_llm)],
    memory: Annotated[MemoryPort, Depends(get_memory)],
    courses: Annotated[CourseApiPort, Depends(get_courses)],
) -> Iterator[SalesChat]:
    try:
        yield SalesChat(
            SalesLanguage(llm), courses, memory, faq=FaqAnswers.local(llm),
            capture=LeadCapture(llm, LeadRepository(session.get_bind().engine), LocalVipReport()),
            save_turn=ConversationRepository(session).save_turn,
        )
    finally:
        # 公共模型工厂按请求创建适配器。真实适配器持有 HTTP 客户端。
        close = getattr(llm, "close", None)
        if callable(close):
            close()
