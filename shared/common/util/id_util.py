"""ID 生成工具：{prefix}_{uuid4().hex[:12]}（02 文档 §2 冻结口径）。"""

from __future__ import annotations

import uuid

# 02 文档 §2 前缀表 —— 全组唯一
ID_PREFIX_STUDENT = "stu"
ID_PREFIX_COURSE = "cou"
ID_PREFIX_CHAPTER = "cha"
ID_PREFIX_VIDEO = "vid"
ID_PREFIX_PRACTICE = "pr"
ID_PREFIX_QUESTION = "q"
ID_PREFIX_ANSWER = "ans"
ID_PREFIX_MESSAGE = "msg"
ID_PREFIX_CONVERSATION = "conv"
ID_PREFIX_LEAD = "lead"
ID_PREFIX_DOCUMENT = "doc"
ID_PREFIX_CHUNK = "chunk"

ID_PREFIXES: tuple[str, ...] = (
    ID_PREFIX_STUDENT,
    ID_PREFIX_COURSE,
    ID_PREFIX_CHAPTER,
    ID_PREFIX_VIDEO,
    ID_PREFIX_PRACTICE,
    ID_PREFIX_QUESTION,
    ID_PREFIX_ANSWER,
    ID_PREFIX_MESSAGE,
    ID_PREFIX_CONVERSATION,
    ID_PREFIX_LEAD,
    ID_PREFIX_DOCUMENT,
    ID_PREFIX_CHUNK,
)

ID_LENGTH = 12


def new_id(prefix: str) -> str:
    """生成业务 ID：{prefix}_{uuid4().hex[:12]}。"""
    if not prefix:
        raise ValueError("ID 前缀不能为空")
    return f"{prefix}_{uuid.uuid4().hex[:ID_LENGTH]}"


def new_student_id() -> str:
    return new_id(ID_PREFIX_STUDENT)


def new_course_id() -> str:
    return new_id(ID_PREFIX_COURSE)


def new_chapter_id() -> str:
    return new_id(ID_PREFIX_CHAPTER)


def new_video_id() -> str:
    return new_id(ID_PREFIX_VIDEO)


def new_practice_id() -> str:
    return new_id(ID_PREFIX_PRACTICE)


def new_question_id() -> str:
    return new_id(ID_PREFIX_QUESTION)


def new_answer_id() -> str:
    return new_id(ID_PREFIX_ANSWER)


def new_message_id() -> str:
    return new_id(ID_PREFIX_MESSAGE)


def new_lead_id() -> str:
    return new_id(ID_PREFIX_LEAD)


def new_document_id() -> str:
    return new_id(ID_PREFIX_DOCUMENT)


def new_chunk_id() -> str:
    return new_id(ID_PREFIX_CHUNK)


def is_valid_id(value: str | None, prefix: str | None = None) -> bool:
    """校验 ID 形状；给出 prefix 时同时校验前缀。"""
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
