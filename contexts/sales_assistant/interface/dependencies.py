"""在请求边界装配营销用例，模型、会话及记忆使用团队依赖。"""

from contextlib import asynccontextmanager
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from api.dependencies import get_memory, get_session
from contexts.sales_assistant.application.chat import SalesChat
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from contexts.sales_assistant.infrastructure.course_api import LocalCourseApiAdapter, open_course_api
from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.lead_capture import LeadCapture
from contexts.sales_assistant.infrastructure.lead_repository import LeadRepository, LocalVipReport
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from shared.infrastructure.config import get_settings
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.memory.port import MemoryPort


@lru_cache(maxsize=8)
def _local_courses(engine: Engine) -> CourseApiPort:
    return LocalCourseApiAdapter(sessionmaker(bind=engine))


@asynccontextmanager
async def sales_lifespan(app: FastAPI):
    settings = get_settings()
    if settings.course_api_mode == "http":
        with open_course_api("http", base_url=settings.course_api_base_url) as adapter:
            yield {"sales_remote_courses": adapter}
    else:
        yield {}


def get_courses(request: Request, session: Annotated[Session, Depends(get_session)]) -> CourseApiPort:
    if get_settings().course_api_mode == "http":
        return request.state.sales_remote_courses
    return _local_courses(session.get_bind().engine)


def get_sales_llm() -> LLMPort:
    if get_settings().llm_provider == "fake":
        return OfflineSalesModel()
    return get_llm(thinking=False)


def get_language(
    llm: Annotated[LLMPort, Depends(get_sales_llm)], courses: Annotated[CourseApiPort, Depends(get_courses)],
) -> SalesLanguage:
    return CustomerLanguage(
        llm, load_questions(), courses=courses, model_routing=get_settings().llm_provider == "deepseek"
    )


def get_sales_chat(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_sales_llm)],
    memory: Annotated[MemoryPort, Depends(get_memory)],
    courses: Annotated[CourseApiPort, Depends(get_courses)],
    language: Annotated[SalesLanguage, Depends(get_language)],
) -> SalesChat:
    return SalesChat(
        language, courses, memory, faq=FaqAnswers.local().resolve,
        capture=LeadCapture(llm, LeadRepository(session.get_bind().engine), LocalVipReport()),
        save_turn=ConversationRepository(session).save_turn,
    )
