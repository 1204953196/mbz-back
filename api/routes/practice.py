"""组员 1 的练习和考试路由，沿用冻结的 JSON 契约。"""

from collections.abc import Iterator
from dataclasses import dataclass
from os import getenv
from typing import Annotated
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, Header, Path, Query, Request
from sqlalchemy.orm import Session

from api.contracts.practice import (
    AvailableVideosResponse,
    ChapterExamRequest,
    PracticeDetailResponse,
    PracticeHistoryResponse,
    PracticePendingResponse,
    PracticeStartRequest,
    PracticeStartResponse,
    PracticeSubmitRequest,
    PracticeSubmitResponse,
)
from api.dependencies import get_llm, get_session
from contexts.exam_grading.infrastructure.adapter import GradingAdapter
from contexts.exam_paper_generation.domain.material import clean
from contexts.exam_paper_generation.infrastructure.adapter import QuestionGenerationAdapter
from contexts.exam_paper_generation.infrastructure.reviewer import QuestionReviewer
from contexts.self_practice.application.service import PracticeService
from contexts.self_practice.infrastructure.course_source import (
    DEFAULT_BASE_URL,
    CourseSource,
    IdentityCache,
    MaterialCache,
)
from contexts.self_practice.infrastructure.model_usage import measure_model
from contexts.self_practice.infrastructure.repository import PracticeRepository
from contexts.self_practice.infrastructure.task_store import PracticeTasks, digest
from shared.common.exception.base import (
    ConflictException,
    ForbiddenException,
    NotFoundException,
    UnauthorizedException,
)
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.llm.port import LLMPort
from shared.infrastructure.web.response import ApiResponse, ok

router = APIRouter(tags=["practice"])
OWNER = "组员1（self_practice）"
StudentHeader = Annotated[str | None, Header(alias="X-Student-Id")]
_material_cache = MaterialCache()
_identity_cache = IdentityCache()


@dataclass(frozen=True)
class PracticeIdentity:
    student_id: str
    source: CourseSource | None = None


def get_practice_identity(
    request: Request,
    course_token: Annotated[str | None, Header(alias="token")] = None,
) -> Iterator[PracticeIdentity]:
    """所有练习接口共用一个入口，学员身份由本地演示配置或上游核验确定。"""
    if course_token is None:
        local_student = getenv("MBZ_LOCAL_PRACTICE_STUDENT")
        if (
            local_student
            and get_settings().app_env == "dev"
            and request.client
            and request.client.host in {"127.0.0.1", "::1"}
        ):
            yield PracticeIdentity(local_student)
            return
        raise UnauthorizedException("请先连接课程平台")
    # 固定上游直连并验证 TLS，不把课程会话交给系统代理。
    with httpx.Client(base_url=DEFAULT_BASE_URL, timeout=10, trust_env=False) as client:
        student_id = _identity_cache.get(course_token)
        if student_id is None:
            student_id = CourseSource(client, course_token, _material_cache).member_id()
            _identity_cache.put(course_token, student_id)
        # 已核验/命中缓存的会话不再重复调用 memberInfo；素材读取仍受 MaterialCache 约束。
        source = CourseSource(client, course_token, _material_cache, student_id=student_id)
        yield PracticeIdentity(student_id, source)


Identity = Annotated[PracticeIdentity, Depends(get_practice_identity)]
TaskKey = Annotated[UUID, Header(alias="Idempotency-Key")]


def get_practice_tasks() -> PracticeTasks:
    return PracticeTasks(get_session_factory())


Tasks = Annotated[PracticeTasks, Depends(get_practice_tasks)]


def _task_response(task: dict) -> ApiResponse:
    """只公开任务状态与最终响应，教材、在途作答、检查点始终留在后端。"""
    return ok(
        {
            "taskId": task["id"],
            "status": task["status"],
            "result": task.get("result"),
            "error": task.get("error"),
        }
    )


def _resumed_response(data: dict) -> ApiResponse:
    """把已存在的未交卷试卷包装成一次已成功的任务，前端无需轮询。"""
    paper = PracticeStartResponse.model_validate(data).model_dump(mode="json", by_alias=True)
    for question in paper["questions"]:
        question["referenceAnswer"] = {}
    return ok({"taskId": "", "status": "succeeded", "result": paper, "error": None})


def _existing_task(
    tasks: PracticeTasks,
    task_id: str,
    student: str,
    operation: str,
    request_data: dict,
) -> dict | None:
    try:
        row = tasks.read(task_id, student)
    except NotFoundException:
        return None
    if row["operation"] != operation or row["request_digest"] != digest(request_data):
        raise ConflictException("该任务标识已用于另一份请求")
    return row


def get_practice_service(
    identity: Identity,
    session: Annotated[Session, Depends(get_session)],
    llm: Annotated[LLMPort, Depends(get_llm)],
) -> Iterator[PracticeService]:
    """仅在练习的 API 入口装配领域，公共依赖模块保持独立。"""
    repo = PracticeRepository(session)
    with measure_model(llm, bind=session.get_bind(), entry="api") as usage:
        generation = QuestionGenerationAdapter(usage.generate, reviewer=QuestionReviewer(usage.review))
        yield PracticeService(repo, generation, GradingAdapter(usage.grade), clean, identity.source)


Service = Annotated[PracticeService, Depends(get_practice_service)]


def _student(identity: PracticeIdentity, claimed: str | None) -> str:
    """保留契约中的学员字段，只用于检查请求与认证身份是否一致。"""
    if claimed is not None and claimed != identity.student_id:
        raise ForbiddenException("请求的学员与当前登录账号不一致")
    return identity.student_id


@router.post("/jobs/start", status_code=202, summary="提交持久化自主练习任务")
def enqueue_start(
    request: PracticeStartRequest,
    key: TaskKey,
    identity: Identity,
    service: Service,
    tasks: Tasks,
) -> ApiResponse:
    student = _student(identity, request.student_id)
    task_id = str(key)
    fields = {"action": "start", **request.model_dump(mode="json")}
    existing = _existing_task(tasks, task_id, student, "generate", fields)
    if existing is not None:
        return _task_response(existing)
    result = service.start(
        student,
        request.course_id,
        [video.video_id for video in request.videos],
        request.course_document,
        defer=lambda payload: tasks.enqueue(task_id, student, "generate", fields, payload),
        course_title=request.course_title,
    )
    if "practice_id" in result:
        return _resumed_response(result)
    return _task_response(result)


@router.post("/jobs/chapter-exam", status_code=202, summary="提交持久化章节考试任务")
def enqueue_exam(
    request: ChapterExamRequest,
    key: TaskKey,
    identity: Identity,
    service: Service,
    tasks: Tasks,
) -> ApiResponse:
    student = _student(identity, request.student_id)
    task_id = str(key)
    fields = {"action": "chapter_exam", **request.model_dump(mode="json")}
    existing = _existing_task(tasks, task_id, student, "generate", fields)
    if existing is not None:
        return _task_response(existing)
    result = service.exam(
        student,
        request.course_id,
        request.chapter_id,
        [video.model_dump() for video in request.videos],
        defer=lambda payload: tasks.enqueue(task_id, student, "generate", fields, payload),
        course_title=request.course_title,
    )
    if "practice_id" in result:
        return _resumed_response(result)
    return _task_response(result)


@router.post("/jobs/submit", status_code=202, summary="提交持久化批改任务")
def enqueue_submit(
    request: PracticeSubmitRequest,
    key: TaskKey,
    identity: Identity,
    service: Service,
    tasks: Tasks,
) -> ApiResponse:
    student = identity.student_id
    task_id = str(key)
    fields = request.model_dump(mode="json")
    existing = _existing_task(tasks, task_id, student, "submit", fields)
    if existing is not None:
        return _task_response(existing)
    # 在接收任务时核对归属。工作进程写成绩前还会再次核对并锁定该考试。
    service.detail(student, request.practice_id)
    return _task_response(tasks.enqueue(task_id, student, "submit", fields, fields))


@router.get("/jobs/current", summary="查询自己正在生成的试卷任务")
def current_job(
    identity: Identity, tasks: Tasks, session_type: str = Query(alias="sessionType")
) -> ApiResponse:
    task = tasks.current_generation(identity.student_id, session_type)
    return _task_response(task) if task is not None else ok(None)


@router.get("/jobs/{task_id}", summary="查询自己的练习任务")
def get_job(task_id: UUID, identity: Identity, tasks: Tasks) -> ApiResponse:
    return _task_response(tasks.read(str(task_id), identity.student_id))


@router.get("/available-videos", summary="可选视频列表")
def available_videos(
    identity: Identity,
    service: Service,
    student_id: str = Query(alias="studentId"),
    course_id: str = Query(alias="courseId"),
) -> ApiResponse:
    data = service.available(_student(identity, student_id), course_id)
    return ok(AvailableVideosResponse.model_validate(data))


@router.post("/start", summary="发起自主练习")
def start(request: PracticeStartRequest, identity: Identity, service: Service) -> ApiResponse:
    data = service.start(
        _student(identity, request.student_id),
        request.course_id,
        [video.video_id for video in request.videos],
        request.course_document,
        course_title=request.course_title,
    )
    return ok(PracticeStartResponse.model_validate(data))


@router.post("/submit", summary="提交判分")
def submit(
    request: PracticeSubmitRequest,
    identity: Identity,
    service: Service,
    student_id: StudentHeader = None,
) -> ApiResponse:
    data = service.submit(
        _student(identity, student_id), request.practice_id, [item.model_dump() for item in request.answers]
    )
    return ok(PracticeSubmitResponse.model_validate(data))


@router.post("/chapter-exam", summary="发起章节考试")
def chapter_exam(request: ChapterExamRequest, identity: Identity, service: Service) -> ApiResponse:
    data = service.exam(
        _student(identity, request.student_id),
        request.course_id,
        request.chapter_id,
        [video.model_dump() for video in request.videos],
        course_title=request.course_title,
    )
    return ok(PracticeStartResponse.model_validate(data))


@router.get("/history", summary="练习/考试记录")
def history(
    identity: Identity,
    service: Service,
    student_id: str = Query(alias="studentId"),
    session_type: str | None = Query(default=None, alias="sessionType"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
) -> ApiResponse:
    return ok(
        PracticeHistoryResponse.model_validate(
            service.history(_student(identity, student_id), session_type, page, page_size)
        )
    )


@router.get("/pending", summary="是否有待提交练习/考试")
def pending_paper(
    identity: Identity,
    service: Service,
    tasks: Tasks,
    student_id: str = Query(alias="studentId"),
    session_type: str = Query(alias="sessionType"),
) -> ApiResponse:
    student = _student(identity, student_id)
    has_paper = service.pending(student, session_type)
    has_task = tasks.current_generation(student, session_type) is not None
    return ok(PracticePendingResponse(has_pending=has_paper or has_task))


@router.get("/current", summary="当前未交卷练习/考试")
def current_practice(
    identity: Identity,
    service: Service,
    student_id: str = Query(alias="studentId"),
    session_type: str = Query(alias="sessionType"),
) -> ApiResponse:
    data = service.current(_student(identity, student_id), session_type)
    return ok(PracticeDetailResponse.model_validate(data) if data else None)


@router.get("/{practiceId}", summary="练习详情/回顾")
def detail(
    identity: Identity,
    service: Service,
    practice_id: str = Path(alias="practiceId"),
    student_id: StudentHeader = None,
) -> ApiResponse:
    data = service.detail(_student(identity, student_id), practice_id)
    return ok(PracticeDetailResponse.model_validate(data))
