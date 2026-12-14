"""在请求边界装配营销用例，模型、会话及记忆使用团队依赖。"""

from contextlib import asynccontextmanager
from functools import lru_cache, partial
from typing import Annotated

from fastapi import Depends, FastAPI, Request
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from api.dependencies import get_memory, get_session
from contexts.sales_assistant.application.chat import SalesChat
from contexts.sales_assistant.domain.ports import CourseApiPort
from contexts.sales_assistant.infrastructure.conversation_repository import ConversationRepository
from contexts.sales_assistant.infrastructure.course_api import (
    LocalCourseApiAdapter,
    match_courses,
    open_course_api,
    read_course_intro,
    title_groups,
)
from contexts.sales_assistant.infrastructure.customer_questions import CustomerLanguage, load_questions
from contexts.sales_assistant.infrastructure.faq import FaqAnswers
from contexts.sales_assistant.infrastructure.kb_answers import KbAnswers
from contexts.sales_assistant.infrastructure.lead_capture import LeadCapture
from contexts.sales_assistant.infrastructure.lead_repository import LeadRepository, LocalVipReport
from contexts.sales_assistant.infrastructure.milvus import get_sales_vectors
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.memory.port import MemoryPort
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.kb_settings import load_kb_settings
from shared.infrastructure.retrieval.port import RetrievalPort

logger = get_logger(__name__)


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


def get_kb_retrieval() -> RetrievalPort:
    return get_sales_vectors()


def kb_retrieval_settings(kb_type: str = "sales") -> tuple[float, int]:
    """读该库的检索阈值 / topK（后台改完读时生效）。

    走 shared 的统一读取：与后台资料库页面显示的阈值同源，
    不会出现「后台写 0.35、线上按 0.45 过滤」这种两套口径。
    """
    return load_kb_settings(get_session_factory(), kb_type)


def faq_then_kb(faq_resolve, kb_resolve):
    """D-20 双通道：已审核 FAQ 直答优先，未命中再走 kb 向量通道。"""

    def resolve(turn, state):
        answer = faq_resolve(turn, state)
        if answer.title:
            return answer
        return kb_resolve(turn, state)

    return resolve


def get_sales_llm() -> LLMPort:
    if get_settings().llm_provider == "fake":
        return OfflineSalesModel()
    return get_llm(thinking=False)


def get_sales_kb() -> KbAnswers:
    threshold, top_k = kb_retrieval_settings("sales")
    return KbAnswers(get_kb_retrieval(), threshold=threshold, top_k=top_k)


def get_language(
    llm: Annotated[LLMPort, Depends(get_sales_llm)], courses: Annotated[CourseApiPort, Depends(get_courses)],
    kb: Annotated[KbAnswers, Depends(get_sales_kb)],
) -> SalesLanguage:
    return CustomerLanguage(
        llm, load_questions(), courses=courses, kb=kb, model_routing=get_settings().llm_provider == "deepseek"
    )


def get_sales_chat(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_sales_llm)],
    memory: Annotated[MemoryPort, Depends(get_memory)],
    courses: Annotated[CourseApiPort, Depends(get_courses)],
    language: Annotated[SalesLanguage, Depends(get_language)],
) -> SalesChat:
    def find_courses(goal: str) -> list[tuple[str, str, str]]:
        hits = get_sales_vectors().search(goal, top_k=24, collection="sales_courses", threshold=0.4)
        return match_courses(session, goal, hits)

    faq = FaqAnswers.local()
    return SalesChat(
        language, courses, memory, faq=faq.resolve,
        capture=LeadCapture(llm, LeadRepository(session.get_bind().engine), LocalVipReport()),
        save_turn=ConversationRepository(session).save_turn,
        course_intro=partial(read_course_intro, session),
        course_search=find_courses,
        title_groups=partial(title_groups, session.get_bind().engine),
    )
