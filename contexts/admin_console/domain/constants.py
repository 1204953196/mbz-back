"""后台资料库领域常量（02 文档 §3.2 枚举 + §4.3 口径）。

枚举取值全组唯一，DB 与接口一律用这里的字符串，不允许散落魔法值。
"""

from __future__ import annotations

# --- 知识库类型 ---
KB_TYPE_SALES = "sales"
KB_TYPE_TEACHING = "teaching"
KB_TYPES: tuple[str, ...] = (KB_TYPE_SALES, KB_TYPE_TEACHING)

# --- 会话助手类型（D-17 分表：sales_messages / teaching_messages）---
#: 会话管理按助手类型区分展示与选表；表名即归属，无 source 列。
ASSISTANT_TYPE_SALES = KB_TYPE_SALES
ASSISTANT_TYPE_TEACHING = KB_TYPE_TEACHING
ASSISTANT_TYPES: tuple[str, ...] = (ASSISTANT_TYPE_SALES, ASSISTANT_TYPE_TEACHING)

# --- 会话消息角色（02 文档 §3.2 conversationRole）---
CONVERSATION_ROLE_USER = "user"
CONVERSATION_ROLE_ASSISTANT = "assistant"
CONVERSATION_ROLES: tuple[str, ...] = (CONVERSATION_ROLE_USER, CONVERSATION_ROLE_ASSISTANT)

# --- 检索集合（D-19：两库独立，互不串）---
COLLECTION_SALES_KB = "sales_kb"
COLLECTION_TEACHING_KB = "teaching_kb"
COLLECTION_BY_KB_TYPE: dict[str, str] = {
    KB_TYPE_SALES: COLLECTION_SALES_KB,
    KB_TYPE_TEACHING: COLLECTION_TEACHING_KB,
}

# --- 资料状态（documentStatus）---
STATUS_UPLOADED = "uploaded"
STATUS_PARSING = "parsing"
STATUS_CHUNKED = "chunked"
STATUS_PENDING_REVIEW = "pending_review"
STATUS_REJECTED = "rejected"
STATUS_EMBEDDING = "embedding"
STATUS_PUBLISHED = "published"
STATUS_DISABLED = "disabled"
STATUS_FAILED = "failed"

DOCUMENT_STATUSES: tuple[str, ...] = (
    STATUS_UPLOADED,
    STATUS_PARSING,
    STATUS_CHUNKED,
    STATUS_PENDING_REVIEW,
    STATUS_REJECTED,
    STATUS_EMBEDDING,
    STATUS_PUBLISHED,
    STATUS_DISABLED,
    STATUS_FAILED,
)

# --- 审核动作（reviewAction）---
REVIEW_SUBMIT = "submit"
REVIEW_APPROVE = "approve"
REVIEW_REJECT = "reject"
REVIEW_WITHDRAW = "withdraw"
REVIEW_ACTIONS: tuple[str, ...] = (REVIEW_SUBMIT, REVIEW_APPROVE, REVIEW_REJECT, REVIEW_WITHDRAW)

# --- 线索状态（02 文档 §3.2 leadStatus）---
LEAD_STATUS_NEW = "new"
LEAD_STATUSES: tuple[str, ...] = ("new", "following", "converted", "invalid")

# --- 线索渠道（02 文档 §3.2 leadChannel）---
LEAD_CHANNELS: tuple[str, ...] = ("web", "wechat", "phone", "referral", "other")

# --- 功能权限（adminPermission）---
PERM_KB_SALES = "kb.sales"
PERM_KB_TEACHING = "kb.teaching"
PERM_KB_REVIEW = "kb.review"
PERM_KB_CHUNKS = "kb.chunks"
PERM_KB_SETTINGS = "kb.settings"
PERM_KB_OVERVIEW = "kb.overview"
PERM_AUDIT = "audit"
PERM_USERS = "users"
PERM_SALES_CONVERSATIONS = "sales.conversations"
PERM_SALES_LEADS = "sales.leads"
ADMIN_PERMISSIONS: tuple[str, ...] = (
    PERM_KB_SALES,
    PERM_KB_TEACHING,
    PERM_KB_REVIEW,
    PERM_KB_CHUNKS,
    PERM_KB_SETTINGS,
    PERM_KB_OVERVIEW,
    PERM_AUDIT,
    PERM_USERS,
    PERM_SALES_CONVERSATIONS,
    PERM_SALES_LEADS,
)

#: 知识库类型 -> 该库主权限键（上传 / 列表等基础操作）
PERMISSION_BY_KB_TYPE: dict[str, str] = {
    KB_TYPE_SALES: PERM_KB_SALES,
    KB_TYPE_TEACHING: PERM_KB_TEACHING,
}

# --- 文件类型（fileExt，本期不支持 docx）---
FILE_EXT_PDF = "pdf"
FILE_EXT_MD = "md"
FILE_EXT_TXT = "txt"
FILE_EXTS: tuple[str, ...] = (FILE_EXT_PDF, FILE_EXT_MD, FILE_EXT_TXT)

# --- 异步任务状态 ---
TASK_PENDING = "pending"
TASK_RUNNING = "running"
TASK_SUCCEEDED = "succeeded"
TASK_FAILED = "failed"
TASK_STATUSES: tuple[str, ...] = (TASK_PENDING, TASK_RUNNING, TASK_SUCCEEDED, TASK_FAILED)

# --- 任务阶段（前端进度条展示）---
STAGE_UPLOADED = "uploaded"
STAGE_PARSING = "parsing"
STAGE_CHUNKING = "chunking"
STAGE_EMBEDDING = "embedding"
STAGE_PUBLISHING = "publishing"
STAGE_DONE = "done"
STAGE_FAILED = "failed"

# --- 审计结果（auditResult）---
AUDIT_SUCCESS = "success"
AUDIT_FAILED = "failed"

# --- 审计动作键 ---
ACTION_LOGIN = "auth.login"
ACTION_LOGOUT = "auth.logout"
ACTION_USER_CREATE = "user.create"
ACTION_USER_UPDATE = "user.update"
ACTION_USER_DISABLE = "user.disable"
ACTION_USER_DELETE = "user.delete"
ACTION_DOCUMENT_UPLOAD = "document.upload"
ACTION_DOCUMENT_SUBMIT = "document.submit"
ACTION_DOCUMENT_APPROVE = "document.approve"
ACTION_DOCUMENT_REJECT = "document.reject"
ACTION_DOCUMENT_WITHDRAW = "document.withdraw"
ACTION_DOCUMENT_DISABLE = "document.disable"
ACTION_DOCUMENT_ENABLE = "document.enable"
ACTION_DOCUMENT_UPDATE = "document.update"
ACTION_DOCUMENT_DELETE = "document.delete"
ACTION_CHUNK_EDIT = "chunk.edit"
ACTION_CHUNK_DISABLE = "chunk.disable"
ACTION_INDEX_REBUILD = "index.rebuild"
ACTION_INDEX_ACTIVATE = "index.activate"
ACTION_SETTING_UPDATE = "setting.update"
ACTION_CONVERSATION_CREATE = "conversation.create"
ACTION_CONVERSATION_APPEND = "conversation.append"
ACTION_CONVERSATION_DELETE = "conversation.delete"
ACTION_CONVERSATION_MESSAGE_DELETE = "conversation.message_delete"

# --- 索引不可用原因 -> 给用户看的中文提示 ---
#: 回滚到历史版本时索引数据已经不在，提示里要给出可执行的下一步。
INDEX_UNAVAILABLE_REASON_TEXT: dict[str, str] = {
    "version_not_found": "版本记录不存在",
    "index_missing": "索引数据已丢失",
    "index_empty": "索引里没有数据",
    "index_unreadable": "索引文件已损坏",
    "milvus_unavailable": "向量库暂时不可用",
    "status_check_failed": "无法确认索引状态",
}

# --- 数值口径 ---
#: 检索阈值 / topK 的默认值不在这里定义：它们是**每库**口径，
#: 唯一来源在 shared/infrastructure/retrieval/kb_settings.py
#: （后台页面、营销助手、智能助教读的是同一份，避免页面与线上不一致）。
MAX_TOP_K = 20
MIN_TOP_K = 1
MAX_FILE_SIZE = 50 * 1024 * 1024
CHUNK_MAX_CHARS = 800
CHUNK_OVERLAP_CHARS = 50


# --- 后台默认管理员账号（本地开发用）---
#: 默认登录名；口令优先级：环境变量 ADMIN_PASSWORD > 下面的默认口令。
DEFAULT_ADMIN_USERNAME = "admin"
#: 本地开发默认口令。生产部署必须用 ADMIN_PASSWORD 覆盖，不要沿用它。
DEFAULT_ADMIN_PASSWORD = "123123"
