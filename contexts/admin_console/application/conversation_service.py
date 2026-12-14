"""会话管理用例编排：营销 / 助教会话的列表、详情、新增与删除。

铁律：
- 筛选 / 归组 / 分页 / 时间边界都是确定性计算，纯函数 + 单测，不用 LLM；
- D-17 分表：assistant_type 决定读写 sales_messages 还是 teaching_messages，
  admin 只经 ConversationRepositoryPort 访问，不 import 其它 context；
- 每次写操作写审计，审计失败只留 ERROR 日志、不影响主流程；
- 业务错误抛 AppException 子类，用例里不做 HTTP 相关的事。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from contexts.admin_console.domain.constants import (
    ACTION_CONVERSATION_APPEND,
    ACTION_CONVERSATION_CREATE,
    ACTION_CONVERSATION_DELETE,
    ACTION_CONVERSATION_MESSAGE_DELETE,
    ASSISTANT_TYPES,
    AUDIT_SUCCESS,
    CONVERSATION_ROLES,
)
from contexts.admin_console.domain.models import ConversationMessage, ConversationSummary
from contexts.admin_console.domain.ports import (
    AuditRepositoryPort,
    ConversationRepositoryPort,
)
from shared.common.exception.base import (
    BadRequestException,
    BusinessRuleViolationException,
    NotFoundException,
)
from shared.common.util.date_util import from_iso, utcnow
from shared.common.util.id_util import (
    ID_PREFIX_CONVERSATION,
    is_valid_id,
    new_conversation_id,
    new_message_id,
)
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


def require_assistant_type(value: str) -> str:
    """助手类型白名单校验（sales / teaching）。"""
    if value not in ASSISTANT_TYPES:
        raise BusinessRuleViolationException("助手类型只能是 sales 或 teaching")
    return value


def require_role(value: str) -> str:
    """消息角色白名单校验（user / assistant）。"""
    if value not in CONVERSATION_ROLES:
        raise BusinessRuleViolationException("消息角色只能是 user 或 assistant")
    return value


def require_page(page: int, page_size: int) -> tuple[int, int]:
    """分页参数校验：page 从 1 起，pageSize 上限 100。"""
    if page < 1 or page_size < 1 or page_size > 100:
        raise BadRequestException("分页参数不合法：page 从 1 起，pageSize 为 1~100")
    return page, page_size


def parse_time_boundary(value: str | None) -> datetime | None:
    """解析 ISO 8601 时间边界；非法值按 400 拒绝。"""
    if not value:
        return None
    try:
        parsed = from_iso(value)
    except ValueError as exc:
        raise BadRequestException("时间格式不合法，应为 ISO 8601") from exc
    if parsed is None:
        raise BadRequestException("时间格式不合法，应为 ISO 8601")
    return parsed


class ConversationService:
    """会话管理用例（只依赖端口，Fake 可注入）。"""

    def __init__(
        self,
        *,
        conversations: ConversationRepositoryPort,
        audits: AuditRepositoryPort,
    ) -> None:
        self._conversations = conversations
        self._audits = audits

    def list_conversations(
        self,
        *,
        assistant_type: str,
        user_id: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        keyword: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationSummary], int]:
        """会话列表：助手类型 / 用户 / 时间范围 / 关键字筛选 + 分页。"""
        checked = require_assistant_type(assistant_type)
        page, page_size = require_page(page, page_size)
        start_at = parse_time_boundary(start_time)
        end_at = parse_time_boundary(end_time)
        if start_at is not None and end_at is not None and start_at > end_at:
            raise BadRequestException("开始时间不能晚于结束时间")
        return self._conversations.list_conversations(
            assistant_type=checked,
            user_id=user_id or None,
            start_at=start_at,
            end_at=end_at,
            keyword=keyword or None,
            page=page,
            page_size=page_size,
        )

    def list_messages(
        self,
        *,
        assistant_type: str,
        conversation_id: str,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[ConversationMessage], int]:
        """会话详情：按时间正序分页拉完整消息。"""
        checked = require_assistant_type(assistant_type)
        page, page_size = require_page(page, page_size)
        return self._conversations.list_messages(
            assistant_type=checked,
            conversation_id=conversation_id,
            page=page,
            page_size=page_size,
        )

    def create_conversation(
        self,
        *,
        admin_id: str,
        assistant_type: str,
        role: str,
        message: str,
        user_id: str | None = None,
        sources: list[dict[str, Any]] | None = None,
        conversation_id: str | None = None,
    ) -> ConversationMessage:
        """新增会话首条消息。conversationId 缺省则后端生成 conv_ 前缀 ID。"""
        checked = require_assistant_type(assistant_type)
        checked_role = require_role(role)
        text = (message or "").strip()
        if not text:
            raise BadRequestException("消息正文不能为空")
        conv_id = conversation_id or new_conversation_id()
        if not is_valid_id(conv_id, ID_PREFIX_CONVERSATION):
            raise BadRequestException("会话 ID 必须带 conv_ 前缀")
        row = ConversationMessage(
            message_id=new_message_id(),
            conversation_id=conv_id,
            assistant_type=checked,
            user_id=user_id or None,
            role=checked_role,
            message=text,
            sources=tuple(sources) if sources else None,
            created_at=utcnow(),
        )
        created = self._conversations.add_message(row)
        self._audit(
            admin_id,
            ACTION_CONVERSATION_CREATE,
            "conversation",
            conv_id,
            {"assistantType": checked, "role": checked_role, "userId": user_id},
        )
        return created

    def append_message(
        self,
        *,
        admin_id: str,
        assistant_type: str,
        conversation_id: str,
        role: str,
        message: str,
        user_id: str | None = None,
        sources: list[dict[str, Any]] | None = None,
    ) -> ConversationMessage:
        """向已有会话追加消息；会话不存在按 404 拒绝。"""
        checked = require_assistant_type(assistant_type)
        checked_role = require_role(role)
        text = (message or "").strip()
        if not text:
            raise BadRequestException("消息正文不能为空")
        existing, _ = self._conversations.list_messages(
            assistant_type=checked, conversation_id=conversation_id, page=1, page_size=1
        )
        if not existing:
            raise NotFoundException("会话不存在")
        row = ConversationMessage(
            message_id=new_message_id(),
            conversation_id=conversation_id,
            assistant_type=checked,
            user_id=user_id or None,
            role=checked_role,
            message=text,
            sources=tuple(sources) if sources else None,
            created_at=utcnow(),
        )
        created = self._conversations.add_message(row)
        self._audit(
            admin_id,
            ACTION_CONVERSATION_APPEND,
            "conversation",
            conversation_id,
            {"assistantType": checked, "role": checked_role},
        )
        return created

    def delete_conversation(
        self, *, admin_id: str, assistant_type: str, conversation_id: str
    ) -> int:
        """按会话删除（assistant_type 选表，防跨表误删）；空会话按 404 拒绝。"""
        checked = require_assistant_type(assistant_type)
        deleted = self._conversations.delete_conversation(checked, conversation_id)
        if deleted == 0:
            raise NotFoundException("会话不存在")
        self._audit(
            admin_id,
            ACTION_CONVERSATION_DELETE,
            "conversation",
            conversation_id,
            {"assistantType": checked, "deletedCount": deleted},
        )
        return deleted

    def delete_message(
        self, *, admin_id: str, assistant_type: str, message_id: str
    ) -> None:
        """删除单条消息；不存在按 404 拒绝。"""
        checked = require_assistant_type(assistant_type)
        target = self._conversations.get_message(checked, message_id)
        if target is None:
            raise NotFoundException("消息不存在")
        self._conversations.delete_message(checked, message_id)
        self._audit(
            admin_id,
            ACTION_CONVERSATION_MESSAGE_DELETE,
            "conversation_message",
            message_id,
            {"assistantType": checked, "conversationId": target.conversation_id},
        )

    def _audit(
        self,
        admin_id: str,
        action: str,
        target_type: str,
        target_id: str | None,
        detail: dict[str, Any] | None,
    ) -> None:
        """审计写失败只留 ERROR 日志，不影响主流程（与 kb_service 口径一致）。"""
        try:
            self._audits.write(
                admin_id=admin_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                result=AUDIT_SUCCESS,
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计写失败不能影响主流程
            logger.error(
                "event=admin_audit_write_failed",
                action=action,
                error_type=type(exc).__name__,
            )
