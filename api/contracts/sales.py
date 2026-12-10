"""sales 域契约：POST /api/v1/sales/chat（组员2 实现）。"""

from __future__ import annotations

from api.contracts.common import ContractModel


class SalesContext(ContractModel):
    """当前浏览上下文。"""

    subject_id: str | None = None
    sub_subject_id: str | None = None


class SalesSubject(ContractModel):
    """分类节点。"""

    subject_id: str | None = None
    subject_name: str | None = None
    sub_subject_id: str | None = None
    sub_subject_name: str | None = None


class SalesCourse(ContractModel):
    """课程条目（02 文档 §6.1 课程列表形状）。"""

    course_id: str
    course_name: str
    duration_minutes: int | None = None
    cover_url: str | None = None
    intro: str | None = None


class SalesChatRequest(ContractModel):
    """售前咨询请求。"""

    conversation_id: str
    user_id: str | None = None
    message: str
    context: SalesContext = SalesContext()


class SalesChatResponse(ContractModel):
    """售前咨询响应。"""

    reply: str
    intent: str
    subject: SalesSubject | None = None
    sub_subject: SalesSubject | None = None
    courses: list[SalesCourse] = []
    lead_captured: bool = False
    lead_id: str | None = None
    session_id: str | None = None
