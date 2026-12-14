"""HTTP 适配层：把领域结果转成 02 文档 §6.4 的 data 结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from contexts.teaching_assistant.domain.models import (
    AnswerResult,
    ConversationMessage,
    ConversationSummary,
)


def to_payload(result: AnswerResult) -> dict[str, Any]:
    """输出 camelCase 的答疑响应 data。"""
    return {
        "answer": result.answer,
        "sources": [source.to_payload() for source in result.sources],
        "answered": result.answered,
    }


def to_conversation_summary_payload(summary: ConversationSummary) -> dict[str, Any]:
    """会话摘要 → 历史列表条目（camelCase）。"""
    return {
        "conversationId": summary.conversation_id,
        "studentId": summary.student_id,
        "messageCount": summary.message_count,
        "firstQuestion": summary.first_question,
        "startedAt": _to_iso(summary.started_at),
        "lastMessageAt": _to_iso(summary.last_message_at),
    }


def to_message_payload(message: ConversationMessage) -> dict[str, Any]:
    """会话消息 → 历史详情条目（camelCase，sources 已按契约存 camelCase）。"""
    return {
        "messageId": message.message_id,
        "conversationId": message.conversation_id,
        "role": message.role,
        "message": message.message,
        "sources": message.sources,
        "createdAt": _to_iso(message.created_at),
    }


def _to_iso(value: datetime | None) -> str | None:
    """时间统一输出 ISO 8601 字符串，空值保持 null。"""
    return value.isoformat() if value is not None else None
