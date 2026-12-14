"""答疑历史只读接口（组员3）。

在既有 `POST /api/v1/teaching/ask` 之外补充两个只读端点，供前端展示历史会话并续聊：

- GET /api/v1/teaching/conversations?studentId=...&page=&pageSize=
  按学员 ID 分页返回会话摘要（含首条提问，作为列表标题）。
- GET /api/v1/teaching/conversations/{conversationId}/messages?studentId=...&page=&pageSize=
  返回某次会话的完整消息（含助手消息的溯源 sources），前端据此恢复消息流。

口径：
- 纯只读，写路径仍只有 `ask`（D-17：本域独占写 teaching_messages）；
- 归属校验靠 `user_id = studentId` 过滤，查不到就返回空列表，不泄露他人会话；
- 响应统一走 `ok()/page_result()`，不自定义响应结构。

本模块由 `api/routes/teaching.py` 挂到 `/api/v1/teaching` 下。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from api.dependencies import get_session
from contexts.teaching_assistant.infrastructure.repository import (
    SqlAlchemyConversationRepository,
)
from contexts.teaching_assistant.interface.presenter import (
    to_conversation_summary_payload,
    to_message_payload,
)
from shared.infrastructure.web.response import ok, page_result

router = APIRouter(tags=["teaching"])


@router.get("/conversations", summary="答疑历史会话列表", response_model=None)
def list_conversations(
    studentId: str = Query(..., min_length=1, description="学员 ID（外部透传，字符串）"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> dict:
    """按学员 ID 倒序返回历史会话（最近有消息的排前面）。"""
    repository = SqlAlchemyConversationRepository(session)
    summaries, total = repository.list_conversations(
        student_id=studentId,
        page=page,
        page_size=pageSize,
    )
    return ok(
        page_result(
            [to_conversation_summary_payload(summary) for summary in summaries],
            total=total,
            page=page,
            page_size=pageSize,
        )
    ).to_payload()


@router.get(
    "/conversations/{conversationId}/messages",
    summary="答疑历史会话消息",
    response_model=None,
)
def list_messages(
    conversationId: str,
    studentId: str = Query(..., min_length=1, description="学员 ID（外部透传，字符串）"),
    page: int = Query(1, ge=1),
    pageSize: int = Query(50, ge=1, le=100),
    session: Session = Depends(get_session),
) -> dict:
    """返回某次会话的消息（按时间正序，user 在前、assistant 在后）。"""
    repository = SqlAlchemyConversationRepository(session)
    messages, total = repository.list_messages(
        conversation_id=conversationId,
        student_id=studentId,
        page=page,
        page_size=pageSize,
    )
    return ok(
        page_result(
            [to_message_payload(message) for message in messages],
            total=total,
            page=page,
            page_size=pageSize,
        )
    ).to_payload()
