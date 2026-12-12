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
