"""接口层映射：领域对象 -> 接口 data（camelCase）。

转换只在这一层做；DB 是 snake_case，接口是 camelCase，中间不写两套字段名。
"""

from __future__ import annotations

from typing import Any

from contexts.admin_console.domain.models import (
    ConversationMessage,
    ConversationSummary,
    LeadRecord,
    SearchHit,
    TaskState,
)
from shared.common.util.date_util import to_iso
from shared.common.util.string_util import mask_phone, mask_wechat


def admin_user_payload(row: dict[str, Any]) -> dict[str, Any]:
    """admin_users -> 账号 DTO（绝不下发 password_hash）。"""
    permissions = row.get("permissions") or []
    if isinstance(permissions, str):
        permissions = [permissions]
    return {
        "adminId": str(row.get("id") or ""),
        "username": str(row.get("username") or ""),
        "displayName": str(row.get("display_name") or ""),
        "permissions": [str(item) for item in permissions],
        "isActive": bool(row.get("is_active")),
        "lastLoginAt": to_iso(row.get("last_login_at")),
        "createdAt": to_iso(row.get("created_at")),
        "updatedAt": to_iso(row.get("updated_at")),
    }


def document_payload(row: dict[str, Any]) -> dict[str, Any]:
    """kb_documents -> 资料 DTO。"""
    return {
        "documentId": str(row.get("id") or ""),
        "kbType": str(row.get("kb_type") or ""),
        "title": str(row.get("title") or ""),
        "fileName": str(row.get("file_name") or ""),
        "fileExt": str(row.get("file_ext") or ""),
        "fileSize": int(row.get("file_size") or 0),
        "storagePath": str(row.get("storage_path") or ""),
        "courseId": row.get("course_id") or None,
        "chapterId": row.get("chapter_id") or None,
        "pageCount": int(row.get("page_count") or 0),
        "chunkCount": int(row.get("chunk_count") or 0),
        "status": str(row.get("status") or ""),
        "errorMessage": row.get("error_message") or None,
        "isEnabled": bool(row.get("is_enabled")),
        "createdBy": row.get("created_by") or None,
        "reviewedBy": row.get("reviewed_by") or None,
        "reviewedAt": to_iso(row.get("reviewed_at")),
        "reviewComment": row.get("review_comment") or None,
        "createdAt": to_iso(row.get("created_at")),
        "updatedAt": to_iso(row.get("updated_at")),
    }


def chunk_payload(row: dict[str, Any]) -> dict[str, Any]:
    """kb_chunks -> 切片 DTO。"""
    return {
        "chunkId": str(row.get("id") or ""),
        "documentId": str(row.get("document_id") or ""),
        "kbType": str(row.get("kb_type") or ""),
        "seq": int(row.get("seq") or 0),
        "text": str(row.get("text") or ""),
        "headingPath": row.get("heading_path") or None,
        "pageNo": row.get("page_no"),
        "charCount": int(row.get("char_count") or 0),
        "isEnabled": bool(row.get("is_enabled")),
        "createdAt": to_iso(row.get("created_at")),
        "updatedAt": to_iso(row.get("updated_at")),
    }


def version_payload(row: dict[str, Any]) -> dict[str, Any]:
    """kb_index_versions -> 版本 DTO。"""
    return {
        "versionId": str(row.get("id") or ""),
        "kbType": str(row.get("kb_type") or ""),
        "versionNo": int(row.get("version_no") or 0),
        "indexDir": str(row.get("index_dir") or ""),
        "modelName": str(row.get("model_name") or ""),
        "dim": int(row.get("dim") or 0),
        "chunkCount": int(row.get("chunk_count") or 0),
        "docCount": int(row.get("doc_count") or 0),
        "buildSeconds": float(row.get("build_seconds") or 0),
        "isActive": bool(row.get("is_active")),
        "builtAt": to_iso(row.get("built_at")),
    }


def task_payload(state: TaskState) -> dict[str, Any]:
    """任务进度 DTO。"""
    return {
        "taskId": state.task_id,
        "kbType": state.kb_type,
        "documentId": state.document_id,
        "status": state.status,
        "stage": state.stage,
        "percent": int(state.percent),
        "errorMessage": state.error_message,
        "createdAt": to_iso(state.created_at),
        "updatedAt": to_iso(state.updated_at),
    }


def hit_payload(hit: SearchHit) -> dict[str, Any]:
    """检索命中 DTO。"""
    return {
        "chunkId": hit.chunk_id,
        "documentId": hit.document_id,
        "title": hit.title,
        "headingPath": hit.heading_path,
        "pageNo": hit.page_no,
        "text": hit.text,
        "score": hit.score,
        "passed": hit.passed,
    }


def settings_payload(row: dict[str, Any]) -> dict[str, Any]:
    """检索配置 DTO。"""
    return {
        "kbType": str(row.get("kbType") or row.get("kb_type") or ""),
        "threshold": float(row.get("threshold") or 0),
        "topK": int(row.get("topK") or row.get("top_k") or 0),
        "updatedBy": str(row.get("updatedBy") or row.get("updated_by") or ""),
        "updatedAt": to_iso(row.get("updatedAt") or row.get("updated_at")),
    }


def conversation_payload(item: ConversationSummary) -> dict[str, Any]:
    """会话摘要 -> DTO（camelCase）。"""
    return {
        "conversationId": item.conversation_id,
        "assistantType": item.assistant_type,
        "userId": item.user_id,
        "messageCount": int(item.message_count),
        "firstQuestion": item.first_question,
        "lastActiveAt": to_iso(item.last_active_at),
        "createdAt": to_iso(item.started_at),
    }


def message_payload(item: ConversationMessage) -> dict[str, Any]:
    """会话消息 -> DTO（camelCase）。"""
    return {
        "messageId": item.message_id,
        "conversationId": item.conversation_id,
        "assistantType": item.assistant_type,
        "userId": item.user_id,
        "role": item.role,
        "message": item.message,
        "sources": [dict(source) for source in item.sources] if item.sources else None,
        "createdAt": to_iso(item.created_at),
    }


def _wechat_text(item: LeadRecord) -> str:
    """微信号展示：未填或与手机号一致时按手机号口径脱敏。"""
    if not item.wechat:
        return mask_phone(item.phone)
    digits = "".join(character for character in (item.phone or "") if character.isdigit())
    if digits and item.wechat == digits:
        return mask_phone(item.phone)
    return mask_wechat(item.wechat)


def lead_payload(item: LeadRecord) -> dict[str, Any]:
    """营销线索 -> DTO（camelCase）。

    手机号与微信号在接口层脱敏；完整联系方式不出后台。
    微信号未填时按手机号展示（与前端预约表单“不填则同手机号”口径一致）。
    """
    return {
        "leadId": item.lead_id,
        "phone": mask_phone(item.phone),
        "wechat": _wechat_text(item),
        "intentSubject": item.intent_subject,
        "intentPosition": item.intent_position,
        "channel": item.channel,
        "status": item.status,
        "vipReported": item.vip_reported,
        "createdAt": to_iso(item.created_at),
    }
