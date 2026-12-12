"""资料状态机（纯函数；产品方案 §3.4.1）。

状态迁移不合法一律抛 ConflictException（409），由 api/handlers.py 转统一响应。
"""

from __future__ import annotations

from contexts.admin_console.domain.constants import (
    STATUS_CHUNKED,
    STATUS_DISABLED,
    STATUS_EMBEDDING,
    STATUS_FAILED,
    STATUS_PARSING,
    STATUS_PENDING_REVIEW,
    STATUS_PUBLISHED,
    STATUS_REJECTED,
    STATUS_UPLOADED,
)
from shared.common.exception.base import ConflictException

#: 当前状态 -> 允许迁移到的状态
_TRANSITIONS: dict[str, frozenset[str]] = {
    STATUS_UPLOADED: frozenset({STATUS_PARSING, STATUS_FAILED}),
    STATUS_PARSING: frozenset({STATUS_CHUNKED, STATUS_FAILED}),
    STATUS_CHUNKED: frozenset({STATUS_PENDING_REVIEW, STATUS_DISABLED, STATUS_FAILED}),
    STATUS_PENDING_REVIEW: frozenset(
        {STATUS_EMBEDDING, STATUS_REJECTED, STATUS_CHUNKED, STATUS_FAILED}
    ),
    STATUS_REJECTED: frozenset({STATUS_PENDING_REVIEW, STATUS_CHUNKED, STATUS_FAILED}),
    STATUS_EMBEDDING: frozenset({STATUS_PUBLISHED, STATUS_FAILED}),
    STATUS_PUBLISHED: frozenset({STATUS_DISABLED, STATUS_EMBEDDING, STATUS_FAILED}),
    STATUS_DISABLED: frozenset({STATUS_PUBLISHED, STATUS_CHUNKED, STATUS_FAILED}),
    STATUS_FAILED: frozenset({STATUS_PARSING, STATUS_CHUNKED, STATUS_EMBEDDING}),
}

#: 状态的中文名（后台列表展示用，接口只出英文枚举）
STATUS_LABELS: dict[str, str] = {
    STATUS_UPLOADED: "已上传",
    STATUS_PARSING: "解析中",
    STATUS_CHUNKED: "已切块",
    STATUS_PENDING_REVIEW: "待审核",
    STATUS_REJECTED: "已驳回",
    STATUS_EMBEDDING: "向量化中",
    STATUS_PUBLISHED: "已发布",
    STATUS_DISABLED: "已停用",
    STATUS_FAILED: "失败",
}


def can_transition(current: str, target: str) -> bool:
    """判断状态迁移是否合法。"""
    return target in _TRANSITIONS.get(current, frozenset())


def ensure_transition(current: str, target: str) -> None:
    """状态迁移校验；不合法抛 409。"""
    if can_transition(current, target):
        return
    raise ConflictException(
        f"当前状态「{STATUS_LABELS.get(current, current)}」不能变更为"
        f"「{STATUS_LABELS.get(target, target)}」"
    )


def allowed_targets(current: str) -> frozenset[str]:
    """当前状态允许的下一步（供接口层提示）。"""
    return _TRANSITIONS.get(current, frozenset())
