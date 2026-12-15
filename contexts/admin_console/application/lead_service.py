"""营销线索只读用例（D-18 M9）：分页 / 状态 / 渠道 / 时间边界。

铁律：
- 全部确定性计算，不调 LLM；
- 线索 `leads` 只读，写入仍归 sales_assistant；
- 联系方式脱敏在接口层做，用例层只传原始值。
"""

from __future__ import annotations

from contexts.admin_console.application.conversation_service import (
    parse_time_boundary,
    require_page,
)
from contexts.admin_console.domain.constants import LEAD_CHANNELS, LEAD_STATUSES
from contexts.admin_console.domain.models import LeadRecord
from contexts.admin_console.domain.ports import LeadRepositoryPort
from shared.common.exception.base import BadRequestException, BusinessRuleViolationException


def require_lead_status(value: str) -> str:
    """线索状态白名单校验（new / following / converted / invalid）。"""
    if value not in LEAD_STATUSES:
        raise BusinessRuleViolationException("线索状态不合法")
    return value


def require_lead_channel(value: str) -> str:
    """线索渠道白名单校验（web / wechat / phone / referral / other）。"""
    if value not in LEAD_CHANNELS:
        raise BusinessRuleViolationException("线索渠道不合法")
    return value


class LeadService:
    """营销线索只读用例（只依赖端口，Fake 可注入）。"""

    def __init__(self, *, leads: LeadRepositoryPort) -> None:
        self._leads = leads

    def list_leads(
        self,
        *,
        status: str | None = None,
        channel: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[LeadRecord], int]:
        """线索分页：状态 / 渠道 / 创建时间范围筛选，按创建时间倒序。"""
        checked_status = require_lead_status(status) if status else None
        checked_channel = require_lead_channel(channel) if channel else None
        page, page_size = require_page(page, page_size)
        start_at = parse_time_boundary(start_time)
        end_at = parse_time_boundary(end_time)
        if start_at is not None and end_at is not None and start_at > end_at:
            raise BadRequestException("开始时间不能晚于结束时间")
        return self._leads.list_leads(
            status=checked_status,
            channel=checked_channel,
            start_at=start_at,
            end_at=end_at,
            page=page,
            page_size=page_size,
        )
