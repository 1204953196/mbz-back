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
from contexts.sales_assistant.infrastructure.kb_answers import KbAnswers
from contexts.sales_assistant.infrastructure.lead_capture import LeadCapture
from contexts.sales_assistant.infrastructure.lead_repository import LeadRepository, LocalVipReport
from contexts.sales_assistant.infrastructure.offline_model import OfflineSalesModel
from contexts.sales_assistant.infrastructure.sales_language import SalesLanguage
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.factory import get_llm
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.memory.port import MemoryPort
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.factory import build_kb_retrieval
from shared.infrastructure.retrieval.kb_port import KbRetrievalPort
from shared.infrastructure.retrieval.kb_settings import load_kb_settings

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


_kb_retrieval: KbRetrievalPort | None = None


def get_kb_retrieval() -> KbRetrievalPort:
    """营销知识库检索（按 sales_kb + active 版本，D-19）。

    底座由配置 KB_VECTOR_STORE 决定（默认本地 .npy，可切到 Milvus），
    与后台建库走同一个底座，两边数据口径始终一致。
    """
    global _kb_retrieval
    if _kb_retrieval is None:
        settings = get_settings()
        _kb_retrieval = build_kb_retrieval(
            session_factory=get_session_factory(),
            index_root=settings.kb_index_root,
        )
    return _kb_retrieval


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
    threshold, top_k = kb_retrieval_settings("sales")
    faq = FaqAnswers.local()
    kb = KbAnswers(get_kb_retrieval(), threshold=threshold, top_k=top_k)
    return SalesChat(
        language, courses, memory, faq=faq_then_kb(faq.resolve, kb.resolve),
        capture=LeadCapture(llm, LeadRepository(session.get_bind().engine), LocalVipReport()),
        save_turn=ConversationRepository(session).save_turn,
    )
