"""后台管理的领域结果对象（纯数据，无框架依赖）。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class AdminIdentity:
    """当前登录的后台管理员。"""

    admin_id: str
    username: str
    display_name: str
    permissions: tuple[str, ...]

    def has(self, permission: str) -> bool:
        return permission in self.permissions


@dataclass(frozen=True)
class UploadResult:
    """上传结果。"""

    document_id: str
    task_id: str
    status: str


@dataclass(frozen=True)
class ReviewResult:
    """审核结果。"""

    document_id: str
    status: str
    task_id: str | None


@dataclass(frozen=True)
class TaskState:
    """异步任务进度。"""

    task_id: str
    kb_type: str
    document_id: str | None
    status: str
    stage: str
    percent: int
    error_message: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class SearchHit:
    """检索测试命中片段。"""

    chunk_id: str
    document_id: str
    title: str
    heading_path: str
    page_no: int | None
    text: str
    score: float
    passed: bool


@dataclass(frozen=True)
class ConversationSummary:
    """会话摘要：同一 conversation_id 的消息按 D-17 归组后的一行。"""

    conversation_id: str
    assistant_type: str
    user_id: str | None
    message_count: int
    first_question: str
    started_at: datetime
    last_active_at: datetime


@dataclass(frozen=True)
class ConversationMessage:
    """会话消息明细（sales_messages / teaching_messages 一行）。"""

    message_id: str
    conversation_id: str
    assistant_type: str
    user_id: str | None
    role: str
    message: str
    sources: tuple[dict, ...] | None
    created_at: datetime


@dataclass(frozen=True)
class LeadRecord:
    """营销线索（leads 一行，联系方式为原始值；脱敏只在接口层做）。"""

    lead_id: str
    phone: str | None
    wechat: str | None
    intent_subject: str | None
    intent_position: str | None
    channel: str | None
    status: str
    vip_reported: bool
    created_at: datetime
