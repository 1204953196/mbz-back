"""ID 工具（02 文档 §2，D-14 冻结口径）。

两类 ID 严格区分：

- **自建 ID**（本系统生成）：{prefix}_{uuid4().hex[:12]}，前缀见 §2.2
- **外部透传 ID**（既有课程系统）：courseId / chapterId / videoId / studentId，
  **原样透传，不加前缀、不改写、不转数字**

⚠️ JS 精度红线：上游视频 id 形如 2038618714734256130，远超
Number.MAX_SAFE_INTEGER（9007199254740991），一旦以 JSON number 下发，
浏览器会静默丢精度。所有外部 ID 一律以字符串存取与下发。
"""

from __future__ import annotations

import uuid

# --- 02 文档 §2.2 自建 ID 前缀表（全组唯一） ---
ID_PREFIX_PRACTICE = "pr"
ID_PREFIX_QUESTION = "q"
ID_PREFIX_QUESTION_POOL = "qp"
ID_PREFIX_ANSWER = "ans"
ID_PREFIX_MESSAGE = "msg"
ID_PREFIX_CONVERSATION = "conv"
ID_PREFIX_LEAD = "lead"
ID_PREFIX_DOCUMENT = "doc"
ID_PREFIX_CHUNK = "chunk"

# --- 后台管理（D-18 / 02 文档 §2.2）---
ID_PREFIX_KB_DOCUMENT = "kbd"
ID_PREFIX_KB_CHUNK = "kbc"
ID_PREFIX_KB_INDEX_VERSION = "kbi"
ID_PREFIX_KB_RETRIEVAL_SETTING = "kbs"
ID_PREFIX_KB_TASK = "kbt"
ID_PREFIX_ADMIN_USER = "adm"
ID_PREFIX_ADMIN_AUDIT = "aud"

ID_PREFIXES: tuple[str, ...] = (
    ID_PREFIX_PRACTICE,
    ID_PREFIX_QUESTION,
    ID_PREFIX_QUESTION_POOL,
    ID_PREFIX_ANSWER,
    ID_PREFIX_MESSAGE,
    ID_PREFIX_CONVERSATION,
    ID_PREFIX_LEAD,
    ID_PREFIX_DOCUMENT,
    ID_PREFIX_CHUNK,
    ID_PREFIX_KB_DOCUMENT,
    ID_PREFIX_KB_CHUNK,
    ID_PREFIX_KB_INDEX_VERSION,
    ID_PREFIX_KB_RETRIEVAL_SETTING,
    ID_PREFIX_KB_TASK,
    ID_PREFIX_ADMIN_USER,
    ID_PREFIX_ADMIN_AUDIT,
)

#: 外部透传实体（§2.1）：本系统**不生成**这些 ID，只透传。
EXTERNAL_ID_FIELDS: tuple[str, ...] = ("courseId", "chapterId", "videoId", "studentId")

ID_LENGTH = 12


def new_id(prefix: str) -> str:
    """生成自建 ID：{prefix}_{uuid4().hex[:12]}。

    prefix 必须是 §2.2 前缀表里的自建前缀；外部透传 ID 不得走这里。
    """
    if not prefix:
        raise ValueError("ID 前缀不能为空")
    if prefix not in ID_PREFIXES:
        raise ValueError(
            f"未知自建 ID 前缀：{prefix}；可用前缀：{', '.join(ID_PREFIXES)}。"
            "courseId/chapterId/videoId/studentId 属外部透传，原样透传即可"
        )
    return f"{prefix}_{uuid.uuid4().hex[:ID_LENGTH]}"


def external_id(value: object) -> str:
    """把外部 ID 归一为字符串（D-14：禁止以 number 承载外部 ID）。

    Python 侧 int 无精度问题（雪花 ID 19 位仍在 int 范围内），
    但必须转成字符串才能安全下发到浏览器。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        raise TypeError("外部 ID 不能是布尔值")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return repr(value)
    text = str(value).strip()
    return text


def is_external_id(value: object) -> bool:
    """判断是否像一个外部透传 ID（非自建前缀）。"""
    text = external_id(value)
    if not text:
        return False
    head, sep, _tail = text.partition("_")
    if not sep:
        return True
    return head not in ID_PREFIXES


def new_practice_id() -> str:
    return new_id(ID_PREFIX_PRACTICE)


def new_question_id() -> str:
    return new_id(ID_PREFIX_QUESTION)


def new_answer_id() -> str:
    return new_id(ID_PREFIX_ANSWER)


def new_message_id() -> str:
    return new_id(ID_PREFIX_MESSAGE)


def new_conversation_id() -> str:
    return new_id(ID_PREFIX_CONVERSATION)


def new_lead_id() -> str:
    return new_id(ID_PREFIX_LEAD)


def new_document_id() -> str:
    return new_id(ID_PREFIX_DOCUMENT)


def new_chunk_id() -> str:
    return new_id(ID_PREFIX_CHUNK)


def new_kb_document_id() -> str:
    """知识库资料 ID：kbd_xxx（后台管理）。"""
    return new_id(ID_PREFIX_KB_DOCUMENT)


def new_kb_chunk_id() -> str:
    """知识库切片 ID：kbc_xxx（后台管理）。"""
    return new_id(ID_PREFIX_KB_CHUNK)


def new_kb_index_version_id() -> str:
    """知识库索引版本 ID：kbi_xxx（后台管理）。"""
    return new_id(ID_PREFIX_KB_INDEX_VERSION)


def new_kb_setting_id() -> str:
    """知识库检索配置 ID：kbs_xxx（后台管理）。"""
    return new_id(ID_PREFIX_KB_RETRIEVAL_SETTING)


def new_kb_task_id() -> str:
    """后台异步任务 ID：kbt_xxx（后台管理）。"""
    return new_id(ID_PREFIX_KB_TASK)


def new_admin_id() -> str:
    """后台管理员账号 ID：adm_xxx。"""
    return new_id(ID_PREFIX_ADMIN_USER)


def new_audit_id() -> str:
    """后台操作审计 ID：aud_xxx。"""
    return new_id(ID_PREFIX_ADMIN_AUDIT)


def is_valid_id(value: str | None, prefix: str | None = None) -> bool:
    """校验自建 ID 形状；给出 prefix 时同时校验前缀。"""
    if not value or "_" not in value:
        return False
    head, _, tail = value.partition("_")
    if not head or not tail:
        return False
    if prefix is not None and head != prefix:
        return False
    if len(tail) != ID_LENGTH:
        return False
    try:
        int(tail, 16)
    except ValueError:
        return False
    return True
