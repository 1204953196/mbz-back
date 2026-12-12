"""后台管理域契约（02 文档 §6.5，组长冻结）。

统一响应 {code, message, data, traceId} 由 shared 的 ok() 产出；
这里的模型只描述 data 的形状，camelCase 由 Pydantic alias_generator 统一转换。
"""

from __future__ import annotations

from datetime import datetime

from api.contracts.common import ContractModel


class AdminProfile(ContractModel):
    """当前管理员身份。"""

    admin_id: str
    username: str
    display_name: str
    permissions: list[str] = []


class AdminLoginRequest(ContractModel):
    """登录请求。"""

    username: str
    password: str


class AdminLoginResponse(ContractModel):
    """登录响应。"""

    token: str
    expires_at: datetime
    profile: AdminProfile


class AdminIdentityResponse(ContractModel):
    """当前身份与生效权限。"""

    admin_id: str
    username: str
    display_name: str
    permissions: list[str] = []


class KbDocumentDTO(ContractModel):
    """知识库资料。"""

    document_id: str
    kb_type: str
    title: str
    file_name: str
    file_ext: str
    file_size: int
    storage_path: str
    course_id: str | None = None
    chapter_id: str | None = None
    page_count: int = 0
    chunk_count: int = 0
    status: str
    error_message: str | None = None
    is_enabled: bool = True
    created_by: str | None = None
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None
    review_comment: str | None = None
    created_at: datetime
    updated_at: datetime


class KbChunkDTO(ContractModel):
    """知识库切片。"""

    chunk_id: str
    document_id: str
    kb_type: str
    seq: int
    text: str
    heading_path: str | None = None
    page_no: int | None = None
    char_count: int = 0
    is_enabled: bool = True
    created_at: datetime
    updated_at: datetime


class KbIndexVersionDTO(ContractModel):
    """索引版本。"""

    version_id: str
    kb_type: str
    version_no: int
    index_dir: str
    model_name: str
    dim: int
    chunk_count: int
    doc_count: int
    build_seconds: float
    is_active: bool = False
    built_at: datetime


class KbTaskDTO(ContractModel):
    """入库任务进度。"""

    task_id: str
    kb_type: str
    document_id: str | None = None
    status: str
    stage: str
    percent: int = 0
    error_message: str | None = None
    created_at: datetime
    updated_at: datetime


class KbSearchHitDTO(ContractModel):
    """检索命中的片段。"""

    chunk_id: str
    document_id: str
    title: str
    heading_path: str
    page_no: int | None = None
    text: str
    score: float
    passed: bool = False


class KbUploadResponse(ContractModel):
    """上传响应。"""

    document_id: str
    task_id: str
    status: str


class KbReviewRequest(ContractModel):
    """审核请求。"""

    action: str
    comment: str | None = None


class KbReviewResponse(ContractModel):
    """审核响应。"""

    document_id: str
    status: str
    task_id: str | None = None


class KbSearchTestRequest(ContractModel):
    """检索测试请求（不调 LLM）。"""

    kb_type: str
    query: str
    top_k: int | None = None
    threshold: float | None = None


class KbSearchTestResponse(ContractModel):
    """检索测试响应。"""

    hits: list[KbSearchHitDTO] = []
    active_version_no: int | None = None
    threshold: float = 0.35
    top_k: int = 5


class KbSettingsDTO(ContractModel):
    """检索配置。"""

    kb_type: str
    threshold: float
    top_k: int
    updated_by: str = ""
    updated_at: datetime | None = None


class KbSettingsUpdateRequest(ContractModel):
    """检索配置修改。"""

    threshold: float
    top_k: int


class KbOverviewDTO(ContractModel):
    """库概览。"""

    kb_type: str
    collection: str
    active_version_no: int | None = None
    model_name: str | None = None
    dim: int | None = None
    chunk_count: int = 0
    doc_count: int = 0
    built_at: datetime | None = None
    build_seconds: float | None = None
    threshold: float = 0.35
    top_k: int = 5


class KbDocumentUpdateRequest(ContractModel):
    """资料修改（改标题 / 绑定课程章节 / 启停）。"""

    title: str | None = None
    course_id: str | None = None
    chapter_id: str | None = None
    is_enabled: bool | None = None


class KbChunkUpdateRequest(ContractModel):
    """切片修改（编辑正文 / 禁用）。"""

    text: str | None = None
    is_enabled: bool | None = None


class KbRebuildRequest(ContractModel):
    """全量重建。"""

    kb_type: str


class KbRebuildResponse(ContractModel):
    """全量重建响应。"""

    version_id: str | None = None
    version_no: int | None = None
    task_id: str


class SalesLeadDTO(ContractModel):
    """营销线索（脱敏后下发）。"""

    lead_id: str
    phone: str = ""
    wechat: str = ""
    intent_subject: str | None = None
    intent_position: str | None = None
    channel: str | None = None
    status: str = "new"
    vip_reported: bool = False
    created_at: datetime


class SalesLeadListResponse(ContractModel):
    """线索分页。

    契约已冻结；M9（营销会话与线索只读）模块待确认后实现路由。
    """

    items: list[SalesLeadDTO] = []
    total: int = 0
    page: int = 1
    page_size: int = 20
