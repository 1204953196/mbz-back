"""practice 域路由（组员1 实现，组长聚合）。

冻结契约（02 文档 §6.2 / D-05）：
- GET  /practice/available-videos
- POST /practice/start
- POST /practice/submit
- POST /practice/chapter-exam
- GET  /practice/history
- GET  /practice/{practiceId}
"""

from __future__ import annotations

from fastapi import APIRouter, Path, Query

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
from shared.common.exception.base import InternalErrorException

router = APIRouter(tags=["practice"])

#: 接口归属与实现方（D1 契约冻结记录）
OWNER = "组员1（self_practice）"


@router.get("/available-videos", summary="可选视频列表", response_model=None)
def available_videos(
    student_id: str = Query(alias="studentId"),
    course_id: str = Query(alias="courseId"),
) -> dict:
    """可选视频列表 —— 待组员1 实现。"""
    raise InternalErrorException(f"可选视频接口由{OWNER}实现，尚未接入（D1 骨架占位）")


@router.post("/start", summary="发起自主练习", response_model=None)
def start(request: PracticeStartRequest) -> dict:
    """发起自主练习 —— 待组员1 实现。"""
    raise InternalErrorException(f"发起练习接口由{OWNER}实现，尚未接入（D1 骨架占位）")


@router.post("/submit", summary="提交判分", response_model=None)
def submit(request: PracticeSubmitRequest) -> dict:
    """提交判分 —— 待组员1 实现。"""
    raise InternalErrorException(f"提交判分接口由{OWNER}实现，尚未接入（D1 骨架占位）")


@router.post("/chapter-exam", summary="发起章节考试", response_model=None)
def chapter_exam(request: ChapterExamRequest) -> dict:
    """发起章节考试 —— 待组员1 实现。"""
    raise InternalErrorException(f"章节考试接口由{OWNER}实现，尚未接入（D1 骨架占位）")


@router.get("/history", summary="练习/考试记录", response_model=None)
def history(
    student_id: str = Query(alias="studentId"),
    session_type: str | None = Query(default=None, alias="sessionType"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100, alias="pageSize"),
) -> dict:
    """练习/考试记录 —— 待组员1 实现。"""
    raise InternalErrorException(f"练习记录接口由{OWNER}实现，尚未接入（D1 骨架占位）")


@router.get("/{practice_id}", summary="练习详情/回顾", response_model=None)
def detail(practice_id: str = Path(alias="practiceId")) -> dict:
    """练习详情 —— 待组员1 实现。"""
    raise InternalErrorException(f"练习详情接口由{OWNER}实现，尚未接入（D1 骨架占位）")
