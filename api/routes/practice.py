"""组员 1 的练习和考试路由，沿用冻结的 JSON 契约。"""

from collections.abc import Iterator
from typing import Annotated

import httpx
from fastapi import APIRouter, Depends, Header, Path, Query
from sqlalchemy.orm import Session

from api.contracts.practice import (
    AvailableVideosResponse,
    ChapterExamRequest,
    PracticeDetailResponse,
    PracticeHistoryResponse,
    PracticeStartRequest,
    PracticeStartResponse,
    PracticeSubmitRequest,
    PracticeSubmitResponse,
)
from api.dependencies import get_llm, get_session
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.infrastructure.course_source import DEFAULT_BASE_URL, CourseSource, MaterialCache
from contexts.self_practice.infrastructure.repository import PracticeRepository
from shared.common.exception.base import BadRequestException
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.web.response import ApiResponse, ok

router = APIRouter(tags=["practice"])
OWNER = "组员1（self_practice）"
StudentHeader = Annotated[str | None, Header(alias="X-Student-Id")]
_material_cache = MaterialCache()


def get_practice_service(
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_llm)],
    course_token: Annotated[str | None, Header(alias="token")] = None,
) -> Iterator[PracticeService]:
    """仅在练习的 API 入口装配领域，公共依赖模块保持独立。"""
    repo = PracticeRepository(session)
    generation = QuestionGenerationAdapter(llm)
    grading = GradingAdapter(llm)
    if course_token is None:
        yield PracticeService(repo, generation, grading, clean)
        return
    with httpx.Client(base_url=DEFAULT_BASE_URL, timeout=10) as client:
        yield PracticeService(
            repo, generation, grading, clean, CourseSource(client, course_token, _material_cache)
        )


Service = Annotated[PracticeService, Depends(get_practice_service)]


def _student(value: str | None) -> str:
    """按 04 的模块约定读取归属标识，保留冻结的请求体。"""
    if not value or not value.strip():
        raise BadRequestException("缺少 X-Student-Id 请求头")
    return value.strip()


@router.get("/available-videos", summary="可选视频列表")
def available_videos(
    service: Service,
    student_id: str = Query(alias="studentId"),
    course_id: str = Query(alias="courseId"),
) -> ApiResponse:
    return ok(AvailableVideosResponse.model_validate(service.available(student_id, course_id)))


@router.post("/start", summary="发起自主练习")
def start(request: PracticeStartRequest, service: Service) -> ApiResponse:
    data = service.start(
        request.student_id,
        request.course_id,
        [video.video_id for video in request.videos],
        request.course_document,
    )
    return ok(PracticeStartResponse.model_validate(data))


@router.post("/submit", summary="提交判分")
def submit(request: PracticeSubmitRequest, service: Service, student_id: StudentHeader = None) -> ApiResponse:
    data = service.submit(
        _student(student_id), request.practice_id, [item.model_dump() for item in request.answers]
    )
    return ok(PracticeSubmitResponse.model_validate(data))


@router.post("/chapter-exam", summary="发起章节考试")
def chapter_exam(request: ChapterExamRequest, service: Service) -> ApiResponse:
    data = service.exam(
        request.student_id,
        request.course_id,
        request.chapter_id,
        [video.model_dump() for video in request.videos],
    )
    return ok(PracticeStartResponse.model_validate(data))


@router.get("/history", summary="练习/考试记录")
def history(
    service: Service,
    student_id: str = Query(alias="studentId"),
    session_type: str | None = Query(default=None, alias="sessionType"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
) -> ApiResponse:
    return ok(
        PracticeHistoryResponse.model_validate(service.history(student_id, session_type, page, page_size))
    )


@router.get("/{practiceId}", summary="练习详情/回顾")
def detail(
    service: Service, practice_id: str = Path(alias="practiceId"), student_id: StudentHeader = None
) -> ApiResponse:
    return ok(PracticeDetailResponse.model_validate(service.detail(_student(student_id), practice_id)))
