"""后台管理 HTTP 路由（挂在 /api/v1/admin 下）。

统一响应 {code, message, data, traceId} 由 shared 的 ok() 产出；
业务错误一律抛 AppException 子类，由 api/handlers.py 转统一响应，route 里不写 try/except。
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, Header, Query, UploadFile
from fastapi import Path as PathParam

from api.contracts.admin import (
    AdminLoginRequest,
    KbChunkUpdateRequest,
    KbDocumentUpdateRequest,
    KbRebuildRequest,
    KbReviewRequest,
    KbSearchTestRequest,
    KbSettingsUpdateRequest,
)
from contexts.admin_console.domain.constants import (
    FILE_EXTS,
    KB_TYPES,
    PERM_KB_CHUNKS,
    PERM_KB_OVERVIEW,
    PERM_KB_REVIEW,
    PERM_KB_SETTINGS,
    PERMISSION_BY_KB_TYPE,
)
from contexts.admin_console.domain.models import AdminIdentity
from contexts.admin_console.interface.dependencies import (
    AdminIdentityDep,
    ensure_permission,
    get_auth_service,
    get_kb_service,
)
from contexts.admin_console.interface.schemas import (
    chunk_payload,
    document_payload,
    hit_payload,
    settings_payload,
    task_payload,
    version_payload,
)
from shared.common.exception.base import BusinessRuleViolationException
from shared.common.util.date_util import to_iso
from shared.infrastructure.web.response import ok, page_result

router = APIRouter(tags=["admin"])


def _require_kb_type(kb_type: str) -> str:
    """校验知识库类型。"""
    if kb_type not in KB_TYPES:
        raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
    return kb_type


def _require_kb_permission(identity: AdminIdentity, kb_type: str) -> None:
    """按库校验权限（营销库 kb.sales / 助教库 kb.teaching）。"""
    ensure_permission(identity, PERMISSION_BY_KB_TYPE[kb_type])


@router.post("/auth/login", summary="后台登录")
def login(payload: AdminLoginRequest) -> dict:
    """账号密码登录，返回令牌、有效期与身份信息。"""
    data = get_auth_service().login(username=payload.username, password=payload.password)
    return ok(data).to_payload()


@router.post("/auth/logout", summary="退出登录")
def logout(x_admin_token: Annotated[str, Header(alias="X-Admin-Token")] = "") -> dict:
    """撤销当前令牌。"""
    get_auth_service().logout(x_admin_token or "")
    return ok(None).to_payload()


@router.get("/auth/me", summary="当前身份")
def me(identity: AdminIdentityDep) -> dict:
    """当前登录管理员与生效权限。"""
    return ok(
        {
            "adminId": identity.admin_id,
            "username": identity.username,
            "displayName": identity.display_name,
            "permissions": list(identity.permissions),
        }
    ).to_payload()


@router.post("/kb/documents", summary="上传资料")
async def upload_document(
    identity: AdminIdentityDep,
    file: Annotated[UploadFile, File()],
    kb_type: Annotated[str, Form(alias="kbType")],
    title: Annotated[str, Form()],
    course_id: Annotated[str | None, Form(alias="courseId")] = None,
    chapter_id: Annotated[str | None, Form(alias="chapterId")] = None,
) -> dict:
    """multipart 上传：file / kbType / title / 可选 courseId / chapterId。"""
    checked_type = _require_kb_type(kb_type)
    _require_kb_permission(identity, checked_type)
    file_name = file.filename or "upload"
    file_ext = Path(file_name).suffix.lower().lstrip(".")
    if file_ext not in FILE_EXTS:
        raise BusinessRuleViolationException("只支持 PDF、Markdown、TXT 三种格式")
    content = await file.read()
    result = get_kb_service().upload(
        admin_id=identity.admin_id,
        kb_type=checked_type,
        title=title,
        file_name=file_name,
        file_ext=file_ext,
        content=content,
        course_id=course_id,
        chapter_id=chapter_id,
    )
    return ok(
        {
            "documentId": result.document_id,
            "taskId": result.task_id,
            "status": result.status,
        }
    ).to_payload()


@router.get("/kb/documents", summary="资料列表")
def list_documents(
    identity: AdminIdentityDep,
    kb_type: Annotated[str, Query(alias="kbType")],
    keyword: str | None = None,
    status: str | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> dict:
    """分页列表：kbType / keyword / status / page / pageSize。"""
    checked_type = _require_kb_type(kb_type)
    _require_kb_permission(identity, checked_type)
    items, total = get_kb_service().list_documents(
        kb_type=checked_type,
        keyword=keyword,
        status=status,
        page=page,
        page_size=page_size,
    )
    return ok(
        page_result(
            [document_payload(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    ).to_payload()


@router.get("/kb/documents/{documentId}", summary="资料详情")
def get_document(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
) -> dict:
    """资料详情：阶段、失败原因、审核信息。"""
    document = get_kb_service().get_document(document_id)
    _require_kb_permission(identity, str(document.get("kb_type") or ""))
    return ok(document_payload(document)).to_payload()


@router.patch("/kb/documents/{documentId}", summary="修改资料")
def update_document(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
    payload: KbDocumentUpdateRequest,
) -> dict:
    """改标题 / 绑定课程章节 / 启停。"""
    # 先按资料所属库校验权限，再动数据：权限不过时不允许产生任何副作用。
    existing = get_kb_service().get_document(document_id)
    _require_kb_permission(identity, str(existing.get("kb_type") or ""))
    document = get_kb_service().update_document(
        admin_id=identity.admin_id,
        document_id=document_id,
        title=payload.title,
        course_id=payload.course_id,
        chapter_id=payload.chapter_id,
        is_enabled=payload.is_enabled,
    )
    return ok(document_payload(document)).to_payload()


@router.delete("/kb/documents/{documentId}", summary="删除资料")
def delete_document(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
) -> dict:
    """删除资料并重建索引（已发布的资料会从 active 版本里剔除）。"""
    document = get_kb_service().get_document(document_id)
    _require_kb_permission(identity, str(document.get("kb_type") or ""))
    get_kb_service().delete_document(admin_id=identity.admin_id, document_id=document_id)
    return ok(None).to_payload()


@router.get("/kb/documents/{documentId}/chunks", summary="切片列表")
def list_chunks(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
) -> dict:
    """按顺序分页展示切片正文。"""
    document = get_kb_service().get_document(document_id)
    _require_kb_permission(identity, str(document.get("kb_type") or ""))
    items, total = get_kb_service().list_chunks(document_id, page=page, page_size=page_size)
    return ok(
        page_result(
            [chunk_payload(item) for item in items],
            total=total,
            page=page,
            page_size=page_size,
        )
    ).to_payload()


@router.patch("/kb/chunks/{chunkId}", summary="编辑切片")
def update_chunk(
    identity: AdminIdentityDep,
    chunk_id: Annotated[str, PathParam(alias="chunkId")],
    payload: KbChunkUpdateRequest,
) -> dict:
    """编辑切片正文 / 禁用单条（改完必须重新提审并重建索引）。"""
    ensure_permission(identity, PERM_KB_CHUNKS)
    chunk = get_kb_service().update_chunk(
        admin_id=identity.admin_id,
        chunk_id=chunk_id,
        text=payload.text,
        is_enabled=payload.is_enabled,
    )
    return ok(chunk_payload(chunk)).to_payload()


@router.post("/kb/documents/{documentId}/submit", summary="提交审核")
def submit_document(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
) -> dict:
    """提交审核。"""
    document = get_kb_service().get_document(document_id)
    _require_kb_permission(identity, str(document.get("kb_type") or ""))
    result = get_kb_service().submit(admin_id=identity.admin_id, document_id=document_id)
    return ok(
        {"documentId": result.document_id, "status": result.status, "taskId": result.task_id}
    ).to_payload()


@router.post("/kb/documents/{documentId}/review", summary="审核资料")
def review_document(
    identity: AdminIdentityDep,
    document_id: Annotated[str, PathParam(alias="documentId")],
    payload: KbReviewRequest,
) -> dict:
    """审核通过（触发向量化与版本切换）/ 驳回 / 撤回。"""
    ensure_permission(identity, PERM_KB_REVIEW)
    result = get_kb_service().review(
        admin_id=identity.admin_id,
        document_id=document_id,
        action=payload.action,
        comment=payload.comment,
    )
    return ok(
        {"documentId": result.document_id, "status": result.status, "taskId": result.task_id}
    ).to_payload()


@router.get("/kb/tasks/{taskId}", summary="入库任务进度")
def get_task(
    identity: AdminIdentityDep,
    task_id: Annotated[str, PathParam(alias="taskId")],
) -> dict:
    """任务阶段、百分比与失败原因。"""
    state = get_kb_service().task(task_id)
    # 任务按库隔离：只能查自己有权访问的库的任务进度。
    _require_kb_permission(identity, state.kb_type)
    return ok(task_payload(state)).to_payload()


@router.get("/kb/indexes", summary="索引版本列表")
def list_indexes(
    identity: AdminIdentityDep,
    kb_type: Annotated[str, Query(alias="kbType")],
) -> dict:
    """版本列表 + 当前生效版本号。"""
    checked_type = _require_kb_type(kb_type)
    _require_kb_permission(identity, checked_type)
    items, active_no = get_kb_service().list_indexes(checked_type)
    return ok(
        {
            "items": [version_payload(item) for item in items],
            "activeVersionNo": active_no,
        }
    ).to_payload()


@router.post("/kb/indexes/rebuild", summary="全量重建索引")
def rebuild_index(identity: AdminIdentityDep, payload: KbRebuildRequest) -> dict:
    """全量重建该库索引（后台线程），返回 taskId 供轮询。"""
    checked_type = _require_kb_type(payload.kb_type)
    _require_kb_permission(identity, checked_type)
    task_id = get_kb_service().rebuild_index(
        admin_id=identity.admin_id, kb_type=checked_type
    )
    return ok({"taskId": task_id, "versionId": None, "versionNo": None}).to_payload()


@router.post("/kb/indexes/{versionId}/activate", summary="切换生效版本")
def activate_index(
    identity: AdminIdentityDep,
    version_id: Annotated[str, PathParam(alias="versionId")],
) -> dict:
    """回滚到指定版本（该版本成为 active）。"""
    # 先看这个版本属于哪个库，再要那个库的权限键：
    # 权限判断是 ANY-of 语义，若直接放行，持有 kb.sales 的人就能回滚助教库索引。
    target = get_kb_service().get_index_version(version_id)
    _require_kb_permission(identity, str(target.get("kb_type") or ""))
    version = get_kb_service().activate_index(
        admin_id=identity.admin_id, version_id=version_id
    )
    return ok(version_payload(version)).to_payload()


@router.post("/kb/search-test", summary="检索测试")
def search_test(identity: AdminIdentityDep, payload: KbSearchTestRequest) -> dict:
    """检索测试（不调 LLM）：返回片段、分数与是否过阈值。"""
    checked_type = _require_kb_type(payload.kb_type)
    _require_kb_permission(identity, checked_type)
    result = get_kb_service().search_test(
        kb_type=checked_type,
        query=payload.query,
        top_k=payload.top_k,
        threshold=payload.threshold,
    )
    return ok(
        {
            "hits": [hit_payload(hit) for hit in result["hits"]],
            "activeVersionNo": result["activeVersionNo"],
            "threshold": result["threshold"],
            "topK": result["topK"],
        }
    ).to_payload()


@router.get("/kb/overview", summary="库概览")
def overview(
    identity: AdminIdentityDep,
    kb_type: Annotated[str, Query(alias="kbType")],
) -> dict:
    """资料数、切片数、active 版本、模型与阈值。"""
    checked_type = _require_kb_type(kb_type)
    # 冻结契约 §6.5：库概览走独立权限键 kb.overview，不绑某一个库。
    ensure_permission(identity, PERM_KB_OVERVIEW)
    data = get_kb_service().overview(checked_type)
    return ok(
        {
            "kbType": data["kbType"],
            "collection": data["collection"],
            "activeVersionNo": data["activeVersionNo"],
            "modelName": data["modelName"],
            "dim": data["dim"],
            "chunkCount": data["chunkCount"],
            "docCount": data["docCount"],
            # 时间与耗时与 /kb/indexes 的口径保持一致：ISO 8601 带时区、耗时是数字。
            "builtAt": to_iso(data["builtAt"]),
            "buildSeconds": float(data["buildSeconds"] or 0),
            "threshold": data["threshold"],
            "topK": data["topK"],
        }
    ).to_payload()


@router.get("/kb/settings/{kbType}", summary="读取检索配置")
def get_settings(
    identity: AdminIdentityDep,
    kb_type: Annotated[str, PathParam(alias="kbType")],
) -> dict:
    """阈值 / topK（读时生效）。"""
    checked_type = _require_kb_type(kb_type)
    ensure_permission(identity, PERM_KB_SETTINGS)
    return ok(settings_payload(get_kb_service().get_settings(checked_type))).to_payload()


@router.put("/kb/settings/{kbType}", summary="修改检索配置")
def update_settings(
    identity: AdminIdentityDep,
    kb_type: Annotated[str, PathParam(alias="kbType")],
    payload: KbSettingsUpdateRequest,
) -> dict:
    """改阈值 / topK，立即生效并写审计。"""
    checked_type = _require_kb_type(kb_type)
    ensure_permission(identity, PERM_KB_SETTINGS)
    data = get_kb_service().update_settings(
        admin_id=identity.admin_id,
        kb_type=checked_type,
        threshold=payload.threshold,
        top_k=payload.top_k,
    )
    return ok(settings_payload(data)).to_payload()

