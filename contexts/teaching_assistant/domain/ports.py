"""teaching_assistant 端口定义（06 任务卡 §4/§6）。"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from contexts.teaching_assistant.domain.models import ConversationMessage, ConversationSummary


@runtime_checkable
class ConversationRepositoryPort(Protocol):
    """助教会话仓库端口。"""

    def save_messages(self, messages: list[ConversationMessage]) -> None:
        """保存一轮消息（user + assistant）。"""
        ...

    def list_messages(
        self,
        *,
        conversation_id: str,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        """按会话 ID + 学员 ID 分页拉取消息，返回 (消息列表, 总数)。"""
        ...

    def list_conversations(
        self,
        *,
        student_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        """按学员 ID 分页拉取会话摘要，返回 (会话列表, 总数)。"""
        ...
