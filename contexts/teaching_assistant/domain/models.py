"""teaching_assistant 领域模型：切块、溯源、回答结果、会话消息。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class Chunk(BaseModel):
    """课件切块产物（06 任务卡 §3）。"""

    chunk_id: str
    text: str
    heading_path: str
    chapter_id: str
    doc_id: str
    title: str

    def to_record(self) -> dict[str, Any]:
        """转成 chunks.jsonl 的一行：顶层字段 + 检索端口需要的 metadata。"""
        metadata = {
            "chunkId": self.chunk_id,
            "chapterId": self.chapter_id,
            "docId": self.doc_id,
            "title": self.title,
            "headingPath": self.heading_path,
        }
        return {
            "chunkId": self.chunk_id,
            "text": self.text,
            "headingPath": self.heading_path,
            "chapterId": self.chapter_id,
            "docId": self.doc_id,
            "title": self.title,
            "metadata": metadata,
        }


class SourceRef(BaseModel):
    """溯源片段：能定位到原始课件位置。"""

    chapter_id: str
    title: str
    heading_path: str
    text: str
    score: float

    def to_payload(self) -> dict[str, Any]:
        """按 API 契约输出 camelCase。"""
        return {
            "chapterId": self.chapter_id,
            "title": self.title,
            "headingPath": self.heading_path,
            "text": self.text,
            "score": self.score,
        }


class AnswerResult(BaseModel):
    """答疑结果。"""

    answer: str
    sources: list[SourceRef] = Field(default_factory=list)
    answered: bool = True


class ConversationMessage(BaseModel):
    """一条会话消息（对应 teaching_messages 表）。"""

    message_id: str
    conversation_id: str
    user_id: str | None = None
    role: str
    message: str
    sources: list[dict] | None = None
    created_at: datetime | None = None


class ConversationSummary(BaseModel):
    """会话摘要（按 conversation_id 归组）。"""

    conversation_id: str
    student_id: str | None = None
    message_count: int
    #: 该会话第一条用户提问，前端用作用户可读的历史标题
    first_question: str | None = None
    started_at: datetime | None = None
    last_message_at: datetime | None = None
