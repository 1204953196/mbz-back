"""资料库用例编排：上传入库 -> 解析切块 -> 审核 -> 向量化建库 -> 版本切换 -> 检索测试。

铁律：
- 能确定性算的（切块、字数、页码、版本号、块数统计、状态迁移）一律纯函数 + 单测，不用 LLM；
- 检索测试**不调 LLM**；
- 向量化是慢操作，放后台线程，接口立即返回 taskId 供前端轮询；
- 建库先写新目录、成功后再切 active，失败不动线上版本。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy.exc import SQLAlchemyError

from contexts.admin_console.domain.chunking import chunk_markdown, chunk_pages
from contexts.admin_console.domain.constants import (
    ACTION_CHUNK_DISABLE,
    ACTION_CHUNK_EDIT,
    ACTION_DOCUMENT_APPROVE,
    ACTION_DOCUMENT_DELETE,
    ACTION_DOCUMENT_DISABLE,
    ACTION_DOCUMENT_ENABLE,
    ACTION_DOCUMENT_REJECT,
    ACTION_DOCUMENT_SUBMIT,
    ACTION_DOCUMENT_UPDATE,
    ACTION_DOCUMENT_UPLOAD,
    ACTION_DOCUMENT_WITHDRAW,
    ACTION_INDEX_ACTIVATE,
    ACTION_INDEX_REBUILD,
    ACTION_SETTING_UPDATE,
    AUDIT_FAILED,
    AUDIT_SUCCESS,
    CHUNK_MAX_CHARS,
    CHUNK_OVERLAP_CHARS,
    COLLECTION_BY_KB_TYPE,
    FILE_EXT_PDF,
    FILE_EXTS,
    INDEX_UNAVAILABLE_REASON_TEXT,
    KB_TYPES,
    MAX_FILE_SIZE,
    MAX_TOP_K,
    MIN_TOP_K,
    REVIEW_APPROVE,
    REVIEW_REJECT,
    REVIEW_SUBMIT,
    REVIEW_WITHDRAW,
    STAGE_CHUNKING,
    STAGE_DONE,
    STAGE_EMBEDDING,
    STAGE_FAILED,
    STAGE_PARSING,
    STAGE_PUBLISHING,
    STATUS_CHUNKED,
    STATUS_DISABLED,
    STATUS_EMBEDDING,
    STATUS_FAILED,
    STATUS_PARSING,
    STATUS_PENDING_REVIEW,
    STATUS_PUBLISHED,
    STATUS_REJECTED,
    STATUS_UPLOADED,
    TASK_FAILED,
    TASK_RUNNING,
    TASK_SUCCEEDED,
)
from contexts.admin_console.domain.models import ReviewResult, SearchHit, TaskState, UploadResult
from contexts.admin_console.domain.ports import (
    AdminUserRepositoryPort,
    AuditRepositoryPort,
    BackgroundRunnerPort,
    ChunkRepositoryPort,
    DocumentParserPort,
    DocumentRepositoryPort,
    FileStoragePort,
    IndexBuilderPort,
    IndexVersionRepositoryPort,
    KnowledgeSearchPort,
    RetrievalSettingRepositoryPort,
    TaskRegistryPort,
)
from contexts.admin_console.domain.status import ensure_transition
from shared.common.exception.base import (
    BadRequestException,
    BusinessRuleViolationException,
    ConflictException,
    NotFoundException,
)
from shared.common.util.date_util import utcnow
from shared.common.util.id_util import new_kb_document_id
from shared.infrastructure.observability.logging import get_logger
from shared.infrastructure.retrieval.kb_settings import default_kb_settings

logger = get_logger(__name__)


class KnowledgeBaseService:
    """两个资料库共用的用例集合（营销 / 智能助教只是 kbType 不同）。"""

    def __init__(
        self,
        *,
        documents: DocumentRepositoryPort,
        chunks: ChunkRepositoryPort,
        versions: IndexVersionRepositoryPort,
        settings: RetrievalSettingRepositoryPort,
        audits: AuditRepositoryPort,
        users: AdminUserRepositoryPort,
        storage: FileStoragePort,
        parser: DocumentParserPort,
        embedder_factory: Callable[[], Any],
        index_builder: IndexBuilderPort,
        tasks: TaskRegistryPort,
        runner: BackgroundRunnerPort,
        search: KnowledgeSearchPort,
        chunk_max_chars: int = CHUNK_MAX_CHARS,
        chunk_overlap_chars: int = CHUNK_OVERLAP_CHARS,
        max_file_size: int = MAX_FILE_SIZE,
    ) -> None:
        self._documents = documents
        self._chunks = chunks
        self._versions = versions
        self._settings = settings
        self._audits = audits
        self._users = users
        self._storage = storage
        self._parser = parser
        self._embedder_factory = embedder_factory
        self._index_builder = index_builder
        self._tasks = tasks
        self._runner = runner
        self._search = search
        self._chunk_max_chars = chunk_max_chars
        self._chunk_overlap_chars = chunk_overlap_chars
        self._max_file_size = max_file_size

    # ------------------------------------------------------------------
    # 上传 -> 解析切块
    # ------------------------------------------------------------------
    def upload(
        self,
        *,
        admin_id: str,
        kb_type: str,
        title: str,
        file_name: str,
        file_ext: str,
        content: bytes,
        course_id: str | None = None,
        chapter_id: str | None = None,
    ) -> UploadResult:
        """落盘 + 建资料记录，解析切块放到后台线程。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        if file_ext not in FILE_EXTS:
            self._audit_upload_rejected(
                admin_id, kb_type, file_name, "只支持 PDF、Markdown、TXT 三种格式"
            )
            raise BusinessRuleViolationException("只支持 PDF、Markdown、TXT 三种格式")
        if not title.strip():
            self._audit_upload_rejected(admin_id, kb_type, file_name, "请填写资料标题")
            raise BadRequestException("请填写资料标题")
        if not content:
            self._audit_upload_rejected(admin_id, kb_type, file_name, "上传文件为空")
            raise BadRequestException("上传文件为空")
        if len(content) > self._max_file_size:
            reason = (
                f"文件超过 {self._max_file_size // (1024 * 1024)}MB 上限，请压缩后再上传"
            )
            self._audit_upload_rejected(admin_id, kb_type, file_name, reason)
            raise BusinessRuleViolationException(reason)

        document_id = new_kb_document_id()
        storage_path = self._storage.save(
            kb_type=kb_type,
            document_id=document_id,
            file_name=file_name,
            content=content,
        )
        self._documents.add(
            {
                "id": document_id,
                "kb_type": kb_type,
                "title": title.strip(),
                "file_name": file_name,
                "file_ext": file_ext,
                "file_size": len(content),
                "storage_path": storage_path,
                "course_id": (course_id or None),
                "chapter_id": (chapter_id or None),
                "page_count": 0,
                "chunk_count": 0,
                "status": STATUS_UPLOADED,
                "error_message": None,
                "is_enabled": True,
                "created_by": admin_id,
            }
        )
        task = self._tasks.create(kb_type=kb_type, document_id=document_id)
        self._runner.submit(self._ingest_document, document_id, task.task_id, admin_id)
        self._audit(
            admin_id,
            ACTION_DOCUMENT_UPLOAD,
            "document",
            document_id,
            {
                "kbType": kb_type,
                "fileName": file_name,
                "fileSize": len(content),
                "title": title.strip(),
            },
        )
        return UploadResult(document_id=document_id, task_id=task.task_id, status=STATUS_UPLOADED)

    def _ingest_document(
        self, document_id: str, task_id: str, admin_id: str = ""
    ) -> None:
        """后台线程：解析 -> 切块 -> 落 kb_chunks。"""
        kb_type = ""
        try:
            document = self._documents.get(document_id)
            if document is None:
                raise NotFoundException("资料不存在")
            kb_type = str(document["kb_type"])
            self._documents.update(document_id, status=STATUS_PARSING, error_message=None)
            self._tasks.update(
                task_id, status=TASK_RUNNING, stage=STAGE_PARSING, percent=20
            )

            pages = self._parser.parse(
                storage_path=str(document["storage_path"]),
                file_ext=str(document["file_ext"]),
            )
            self._tasks.update(task_id, stage=STAGE_CHUNKING, percent=60)

            if str(document["file_ext"]) == FILE_EXT_PDF:
                drafts = chunk_pages(
                    pages,
                    max_chars=self._chunk_max_chars,
                    overlap=self._chunk_overlap_chars,
                )
            else:
                text = "\n".join(page_text for _page, page_text in pages)
                drafts = chunk_markdown(
                    text,
                    max_chars=self._chunk_max_chars,
                    overlap=self._chunk_overlap_chars,
                )
            if not drafts:
                raise BusinessRuleViolationException("文件里没有解析出可入库的文字内容")

            self._chunks.replace_for_document(
                document_id, str(document["kb_type"]), drafts
            )
            self._documents.update(
                document_id,
                status=STATUS_CHUNKED,
                chunk_count=len(drafts),
                page_count=len(pages),
                error_message=None,
            )
            self._tasks.update(
                task_id, status=TASK_SUCCEEDED, stage=STAGE_DONE, percent=100
            )
        except Exception as exc:  # noqa: BLE001 - 单份资料失败不影响整体
            message = str(exc)[:500] or type(exc).__name__
            logger.error(
                "event=kb_ingest_failed", document_id=document_id, error_type=type(exc).__name__
            )
            self._safe_update(document_id, status=STATUS_FAILED, error_message=message)
            self._tasks.update(
                task_id, status=TASK_FAILED, stage=STAGE_FAILED, percent=100, error_message=message
            )
            # 入库失败也要留痕（auditResult=failed），否则资料只会静静停在「失败」。
            self._audit(
                admin_id,
                ACTION_DOCUMENT_UPLOAD,
                "document",
                document_id,
                {"kbType": kb_type, "reason": message[:200]},
                result=AUDIT_FAILED,
            )

    # ------------------------------------------------------------------
    # 审核与发布
    # ------------------------------------------------------------------
    def submit(self, *, admin_id: str, document_id: str) -> ReviewResult:
        """提交审核。"""
        document = self._require_document(document_id)
        ensure_transition(str(document["status"]), STATUS_PENDING_REVIEW)
        self._documents.update(document_id, status=STATUS_PENDING_REVIEW)
        self._audit(
            admin_id,
            ACTION_DOCUMENT_SUBMIT,
            "document",
            document_id,
            {"kbType": document["kb_type"]},
        )
        return ReviewResult(document_id=document_id, status=STATUS_PENDING_REVIEW, task_id=None)

    def review(
        self, *, admin_id: str, document_id: str, action: str, comment: str | None = None
    ) -> ReviewResult:
        """审核：通过（触发建库发布）/ 驳回 / 撤回。"""
        document = self._require_document(document_id)
        current = str(document["status"])

        if action == REVIEW_APPROVE:
            ensure_transition(current, STATUS_EMBEDDING)
            # 通过也必须写审核留痕：列表 / 详情的“未审核”由 reviewedBy 判定，
            # 漏写会让已通过的资料一直显示未审核。
            self._documents.update(
                document_id,
                status=STATUS_EMBEDDING,
                error_message=None,
                reviewed_by=admin_id,
                reviewed_at=utcnow(),
                review_comment=(comment or "").strip(),
            )
            task = self._tasks.create(
                kb_type=str(document["kb_type"]), document_id=document_id
            )
            self._runner.submit(self._publish_document, document_id, task.task_id, admin_id)
            self._audit(
                admin_id,
                ACTION_DOCUMENT_APPROVE,
                "document",
                document_id,
                {"kbType": document["kb_type"], "comment": (comment or "")[:200]},
            )
            return ReviewResult(
                document_id=document_id, status=STATUS_EMBEDDING, task_id=task.task_id
            )

        if action == REVIEW_REJECT:
            if not (comment or "").strip():
                raise BusinessRuleViolationException("驳回必须填写审核意见")
            ensure_transition(current, STATUS_REJECTED)
            self._documents.update(
                document_id,
                status=STATUS_REJECTED,
                reviewed_by=admin_id,
                reviewed_at=utcnow(),
                review_comment=(comment or "").strip(),
            )
            self._audit(
                admin_id,
                ACTION_DOCUMENT_REJECT,
                "document",
                document_id,
                {"kbType": document["kb_type"], "comment": (comment or "").strip()[:200]},
            )
            return ReviewResult(document_id=document_id, status=STATUS_REJECTED, task_id=None)

        if action == REVIEW_WITHDRAW:
            ensure_transition(current, STATUS_CHUNKED)
            self._documents.update(document_id, status=STATUS_CHUNKED)
            self._audit(
                admin_id,
                ACTION_DOCUMENT_WITHDRAW,
                "document",
                document_id,
                {"kbType": document["kb_type"]},
            )
            return ReviewResult(document_id=document_id, status=STATUS_CHUNKED, task_id=None)

        if action == REVIEW_SUBMIT:
            return self.submit(admin_id=admin_id, document_id=document_id)

        raise BusinessRuleViolationException("不支持的审核动作")

    def _publish_document(
        self, document_id: str, task_id: str, admin_id: str = ""
    ) -> None:
        """后台线程：全量重建该库索引 -> 切换 active -> 资料置为已发布。"""
        kb_type = ""
        try:
            document = self._require_document(document_id)
            kb_type = str(document["kb_type"])
            self._tasks.update(
                task_id, status=TASK_RUNNING, stage=STAGE_EMBEDDING, percent=10
            )
            version = self._build_index(kb_type, extra_ids=(document_id,))
            self._tasks.update(
                task_id, status=TASK_RUNNING, stage=STAGE_PUBLISHING, percent=90
            )
            self._documents.update(
                document_id, status=STATUS_PUBLISHED, error_message=None
            )
            self._tasks.update(
                task_id, status=TASK_SUCCEEDED, stage=STAGE_DONE, percent=100
            )
            logger.info(
                "event=kb_document_published",
                document_id=document_id,
                kb_type=kb_type,
                version_no=version.get("versionNo"),
            )
        except Exception as exc:  # noqa: BLE001 - 发布失败要显式失败，不动线上版本
            message = str(exc)[:500] or type(exc).__name__
            logger.error(
                "event=kb_publish_failed", document_id=document_id, error_type=type(exc).__name__
            )
            self._safe_update(document_id, status=STATUS_FAILED, error_message=message)
            self._tasks.update(
                task_id, status=TASK_FAILED, stage=STAGE_FAILED, percent=100, error_message=message
            )
            # 发布失败也要留痕（auditResult=failed），否则线上只会看到「没生效」。
            self._audit(
                admin_id,
                ACTION_DOCUMENT_APPROVE,
                "document",
                document_id,
                {"kbType": kb_type, "reason": message[:200]},
                result=AUDIT_FAILED,
            )

    # ------------------------------------------------------------------
    # 索引版本
    # ------------------------------------------------------------------
    def rebuild_index(self, *, admin_id: str, kb_type: str) -> str:
        """全量重建该库索引（后台线程），返回 taskId。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        task = self._tasks.create(kb_type=kb_type, document_id=None)
        self._runner.submit(self._run_rebuild, kb_type, task.task_id, admin_id)
        self._audit(
            admin_id,
            ACTION_INDEX_REBUILD,
            "index",
            None,
            {"kbType": kb_type},
        )
        return task.task_id

    def _run_rebuild(self, kb_type: str, task_id: str, admin_id: str) -> None:
        try:
            self._tasks.update(task_id, status=TASK_RUNNING, stage=STAGE_EMBEDDING, percent=20)
            version = self._build_index(kb_type, extra_ids=())
            self._tasks.update(task_id, status=TASK_SUCCEEDED, stage=STAGE_DONE, percent=100)
            logger.info(
                "event=kb_index_rebuilt",
                kb_type=kb_type,
                version_no=version.get("versionNo"),
                admin_id=admin_id,
            )
        except Exception as exc:  # noqa: BLE001 - 重建失败保持线上版本不变
            message = str(exc)[:500] or type(exc).__name__
            logger.error(
                "event=kb_index_rebuild_failed", kb_type=kb_type, error_type=type(exc).__name__
            )
            self._tasks.update(
                task_id, status=TASK_FAILED, stage=STAGE_FAILED, percent=100, error_message=message
            )
            self._audit(
                admin_id,
                ACTION_INDEX_REBUILD,
                "index",
                None,
                {"kbType": kb_type, "reason": message[:200]},
                result=AUDIT_FAILED,
            )

    def _build_index(self, kb_type: str, *, extra_ids: tuple[str, ...]) -> dict[str, Any]:
        """构建新版本索引并切换 active（先写新目录，成功后再切）。"""
        publishable = self._documents.list_publishable(kb_type, extra_ids=extra_ids)
        document_ids = tuple(str(item["id"]) for item in publishable)
        title_map = {str(item["id"]): item for item in publishable}
        rows = self._chunks.list_for_documents(document_ids)
        records: list[dict[str, Any]] = []
        for row in rows:
            document = title_map.get(str(row["document_id"])) or {}
            chapter_id = document.get("chapter_id") or str(row["document_id"])
            records.append(
                {
                    "chunkId": str(row["id"]),
                    "documentId": str(row["document_id"]),
                    "kbType": kb_type,
                    "title": str(document.get("title") or ""),
                    "headingPath": str(row.get("heading_path") or ""),
                    "pageNo": row.get("page_no"),
                    "seq": row.get("seq"),
                    "chapterId": str(chapter_id),
                    "text": str(row.get("text") or ""),
                }
            )
        version_no = self._versions.next_version_no(kb_type)
        embedder = self._embedder_factory()
        built = self._index_builder.build(
            kb_type=kb_type,
            version_no=version_no,
            chunks=records,
            embedder=embedder,
        )
        version = self._versions.add(
            {
                "id": None,
                "kb_type": kb_type,
                "version_no": built["versionNo"],
                "index_dir": built["indexDir"],
                "model_name": built["modelName"],
                "dim": built["dim"],
                "chunk_count": built["chunkCount"],
                "doc_count": built["docCount"],
                "build_seconds": built["buildSeconds"],
                "is_active": False,
                # 建库时间由服务层显式写入（ORM 也有默认值兜底）：契约要求非空，
                # 不写会在插入 kb_index_versions 时报 built_at cannot be null。
                "built_at": utcnow(),
            }
        )
        self._versions.activate(kb_type, str(version["id"]))
        return built

    def get_index_version(self, version_id: str) -> dict[str, Any]:
        """取索引版本（先判归属库、再校验权限时用）。"""
        version = self._versions.get(version_id)
        if version is None:
            raise NotFoundException("索引版本不存在")
        return version

    def activate_index(self, *, admin_id: str, version_id: str) -> dict[str, Any]:
        """回滚：把某个历史版本切为 active。

        切之前先确认目标版本的索引数据还在（向量库集合 / 本地索引目录）：
        DB 里有版本记录 ≠ 数据还在。切到没有数据的历史版本只会让检索变成
        空结果，用户看到的却是「切换成功」——这里直接拒绝，并把原因写进提示。
        """
        version = self._versions.get(version_id)
        if version is None:
            raise NotFoundException("索引版本不存在")
        kb_type = str(version["kb_type"])
        version_no = int(version["version_no"])
        status = self._version_index_status(kb_type, version_no)
        if not bool(status.get("available")):
            reason = str(status.get("reason") or "")
            detail = INDEX_UNAVAILABLE_REASON_TEXT.get(reason, "索引数据不可用")
            raise BusinessRuleViolationException(
                f"版本 v{version_no} 的索引数据不可用（{detail}），无法切换到该版本；"
                "请先执行「全量重建」生成新版本"
            )
        activated = self._versions.activate(kb_type, version_id)
        self._audit(
            admin_id,
            ACTION_INDEX_ACTIVATE,
            "index",
            version_id,
            {"kbType": version["kb_type"], "versionNo": version["version_no"]},
        )
        return activated

    def list_indexes(self, kb_type: str) -> tuple[list[dict[str, Any]], int | None]:
        """版本列表 + 当前生效版本号。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        items = self._versions.list(kb_type)
        active_no = next(
            (int(item["version_no"]) for item in items if item.get("is_active")), None
        )
        return items, active_no

    # ------------------------------------------------------------------
    # 资料与切片
    # ------------------------------------------------------------------
    def list_documents(
        self,
        *,
        kb_type: str,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        return self._documents.list(
            kb_type=kb_type,
            keyword=(keyword or "").strip() or None,
            status=(status or "").strip() or None,
            page=page,
            page_size=page_size,
        )

    def get_document(self, document_id: str) -> dict[str, Any]:
        return self._require_document(document_id)

    def delete_document(self, *, admin_id: str, document_id: str) -> None:
        """删除资料并重建索引（已发布的资料必须从 active 版本里剔除）。"""
        document = self._require_document(document_id)
        kb_type = str(document["kb_type"])
        self._documents.delete(document_id)
        try:
            self._storage.remove(str(document["storage_path"]))
        except Exception as exc:  # noqa: BLE001 - 文件删除失败不阻断数据库删除
            logger.error(
                "event=kb_storage_remove_failed",
                document_id=document_id,
                error_type=type(exc).__name__,
            )
        self._audit(
            admin_id,
            ACTION_DOCUMENT_DELETE,
            "document",
            document_id,
            {"kbType": kb_type, "title": document.get("title")},
        )
        task = self._tasks.create(kb_type=kb_type, document_id=None)
        self._runner.submit(self._run_rebuild, kb_type, task.task_id, admin_id)

    def list_chunks(
        self, document_id: str, *, page: int = 1, page_size: int = 20
    ) -> tuple[list[dict[str, Any]], int]:
        self._require_document(document_id)
        return self._chunks.list(document_id, page=page, page_size=page_size)

    def update_chunk(
        self,
        *,
        admin_id: str,
        chunk_id: str,
        text: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        """编辑切片正文 / 禁用单条（仅 chunked、rejected 状态可改）。"""
        chunk = self._chunks.get(chunk_id)
        if chunk is None:
            raise NotFoundException("切片不存在")
        document = self._require_document(str(chunk["document_id"]))
        status = str(document["status"])
        if status not in (STATUS_CHUNKED, STATUS_REJECTED):
            raise ConflictException("只有已切块或已驳回的资料才能修改切片")
        fields: dict[str, Any] = {}
        if text is not None:
            cleaned = text.strip()
            if not cleaned:
                raise BusinessRuleViolationException("切片正文不能为空")
            fields["text"] = cleaned
            fields["char_count"] = len(cleaned)
        if is_enabled is not None:
            fields["is_enabled"] = bool(is_enabled)
        if not fields:
            raise BadRequestException("没有需要修改的内容")
        self._chunks.update(chunk_id, **fields)
        # 切片变了，索引里的向量即失效：资料退回已切块，必须重新提审并重建版本。
        self._documents.update(str(document["id"]), status=STATUS_CHUNKED)
        action = ACTION_CHUNK_DISABLE if is_enabled is False else ACTION_CHUNK_EDIT
        self._audit(
            admin_id,
            action,
            "chunk",
            chunk_id,
            {"documentId": document["id"], "kbType": document["kb_type"]},
        )
        return self._chunks.get(chunk_id) or {}

    def update_document(
        self,
        *,
        admin_id: str,
        document_id: str,
        title: str | None = None,
        course_id: str | None = None,
        chapter_id: str | None = None,
        is_enabled: bool | None = None,
    ) -> dict[str, Any]:
        """改标题 / 绑定课程章节 / 启停。"""
        document = self._require_document(document_id)
        fields: dict[str, Any] = {}
        if title is not None:
            if not title.strip():
                raise BusinessRuleViolationException("资料标题不能为空")
            fields["title"] = title.strip()
        if course_id is not None:
            fields["course_id"] = course_id.strip() or None
        if chapter_id is not None:
            fields["chapter_id"] = chapter_id.strip() or None
        if is_enabled is not None:
            fields["is_enabled"] = bool(is_enabled)
        if not fields:
            raise BadRequestException("没有需要修改的内容")

        status = str(document["status"])
        if is_enabled is False and status == STATUS_PUBLISHED:
            ensure_transition(status, STATUS_DISABLED)
            fields["status"] = STATUS_DISABLED
            action = ACTION_DOCUMENT_DISABLE
        elif is_enabled is True and status == STATUS_DISABLED:
            ensure_transition(status, STATUS_PUBLISHED)
            fields["status"] = STATUS_PUBLISHED
            action = ACTION_DOCUMENT_ENABLE
        else:
            action = ACTION_DOCUMENT_UPDATE

        self._documents.update(document_id, **fields)
        self._audit(
            admin_id,
            action,
            "document",
            document_id,
            {"kbType": document["kb_type"], "fields": sorted(fields.keys())},
        )
        if "is_enabled" in fields:
            kb_type = str(document["kb_type"])
            task = self._tasks.create(kb_type=kb_type, document_id=None)
            self._runner.submit(self._run_rebuild, kb_type, task.task_id, admin_id)
        return self._require_document(document_id)

    # ------------------------------------------------------------------
    # 检索测试与配置
    # ------------------------------------------------------------------
    def search_test(
        self,
        *,
        kb_type: str,
        query: str,
        top_k: int | None = None,
        threshold: float | None = None,
    ) -> dict[str, Any]:
        """检索测试（不调 LLM）：返回片段、分数与是否过阈值。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        text = (query or "").strip()
        if not text:
            raise BadRequestException("请输入检索问题")
        config = self.get_settings(kb_type)
        effective_top_k = self._validate_top_k(top_k if top_k is not None else int(config["topK"]))
        effective_threshold = (
            self._validate_threshold(threshold if threshold is not None else float(config["threshold"]))
        )
        collection = COLLECTION_BY_KB_TYPE[kb_type]
        raw = self._search.search_raw(text, effective_top_k, collection)
        hits: list[SearchHit] = []
        for item in raw:
            metadata = item.get("metadata") or {}
            score = float(item.get("score") or 0.0)
            hits.append(
                SearchHit(
                    chunk_id=str(item.get("chunkId") or metadata.get("chunkId") or ""),
                    document_id=str(item.get("documentId") or metadata.get("documentId") or ""),
                    title=str(item.get("title") or metadata.get("title") or ""),
                    heading_path=str(item.get("headingPath") or metadata.get("headingPath") or ""),
                    page_no=(
                        item.get("pageNo")
                        if item.get("pageNo") is not None
                        else metadata.get("pageNo")
                    ),
                    text=str(item.get("text") or ""),
                    score=score,
                    passed=score >= effective_threshold,
                )
            )
        active_version_no = self._active_version_no(kb_type)
        return {
            "hits": hits,
            "activeVersionNo": active_version_no,
            "threshold": effective_threshold,
            "topK": effective_top_k,
        }

    def get_settings(self, kb_type: str) -> dict[str, Any]:
        """读该库检索配置；没有配置时给默认值。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        row = self._settings.get(kb_type)
        if row is None:
            # 没有配置行时用各库默认（shared 的单一来源）：
            # 页面显示的阈值必须等于两个助手线上实际生效的阈值。
            threshold, top_k = default_kb_settings(kb_type)
            return {
                "kbType": kb_type,
                "threshold": threshold,
                "topK": top_k,
                "updatedBy": "",
                "updatedAt": None,
            }
        return {
            "kbType": kb_type,
            "threshold": float(row["threshold"]),
            "topK": int(row["top_k"]),
            "updatedBy": str(row.get("updated_by") or ""),
            "updatedAt": row.get("updated_at"),
        }

    def update_settings(
        self,
        *,
        admin_id: str,
        kb_type: str,
        threshold: float,
        top_k: int,
    ) -> dict[str, Any]:
        """改阈值 / topK（读时生效，无需重启）。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        checked_threshold = self._validate_threshold(threshold)
        checked_top_k = self._validate_top_k(top_k)
        before = self.get_settings(kb_type)
        self._settings.upsert(
            kb_type,
            threshold=checked_threshold,
            top_k=checked_top_k,
            updated_by=admin_id,
        )
        self._audit(
            admin_id,
            ACTION_SETTING_UPDATE,
            "setting",
            None,
            {
                "kbType": kb_type,
                "old": {"threshold": before["threshold"], "topK": before["topK"]},
                "new": {"threshold": checked_threshold, "topK": checked_top_k},
            },
        )
        return self.get_settings(kb_type)

    def overview(self, kb_type: str) -> dict[str, Any]:
        """库概览：资料数、切片数、active 版本、模型与阈值。"""
        if kb_type not in KB_TYPES:
            raise BusinessRuleViolationException("知识库类型只能是 sales 或 teaching")
        items, active_no = self.list_indexes(kb_type)
        # 仓储返回的是数据库行（snake_case），对外才转 camelCase；
        # 这里按行字段取 active 版本，取错键会让概览整体显示为空。
        active = next((item for item in items if item.get("is_active")), None)
        if active is not None:
            self._warn_if_index_missing(kb_type)
        settings = self.get_settings(kb_type)
        return {
            "kbType": kb_type,
            "collection": COLLECTION_BY_KB_TYPE[kb_type],
            "activeVersionNo": active_no,
            "modelName": (active or {}).get("model_name"),
            "dim": (active or {}).get("dim"),
            "chunkCount": (active or {}).get("chunk_count", 0),
            "docCount": (active or {}).get("doc_count", 0),
            "builtAt": (active or {}).get("built_at"),
            "buildSeconds": (active or {}).get("build_seconds"),
            "threshold": settings["threshold"],
            "topK": settings["topK"],
        }

    # ------------------------------------------------------------------
    # 任务
    # ------------------------------------------------------------------
    def task(self, task_id: str) -> TaskState:
        state = self._tasks.get(task_id)
        if state is None:
            raise NotFoundException("任务不存在或已过期")
        return state

    # ------------------------------------------------------------------
    # 重启自愈
    # ------------------------------------------------------------------
    def recover_interrupted_documents(self) -> list[str]:
        """重启自愈：把卡在中间态的资料重新排队（幂等，原文件仍在磁盘上）。

        任务表在进程内存里，重启即清空：停在「解析中 / 向量化中」的资料
        再没人推进，页面会永远转圈。这里按状态捞回来重跑；
        跑不动（文件已丢等）由各自的失败分支显式置为 failed。
        """
        recovered: list[str] = []
        for document in self._documents.list_by_statuses(
            (STATUS_UPLOADED, STATUS_PARSING)
        ):
            document_id = str(document["id"])
            task = self._tasks.create(
                kb_type=str(document["kb_type"]), document_id=document_id
            )
            # 补传操作人：失败审计要能追溯到人（上传者），否则重启自愈写出的
            # 失败审计会挂一个空 admin_id。
            self._runner.submit(
                self._ingest_document,
                document_id,
                task.task_id,
                str(document.get("created_by") or ""),
            )
            recovered.append(document_id)
        for document in self._documents.list_by_statuses((STATUS_EMBEDDING,)):
            document_id = str(document["id"])
            task = self._tasks.create(
                kb_type=str(document["kb_type"]), document_id=document_id
            )
            self._runner.submit(
                self._publish_document,
                document_id,
                task.task_id,
                str(document.get("created_by") or ""),
            )
            recovered.append(document_id)
        return recovered

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    def _audit_upload_rejected(
        self, admin_id: str, kb_type: str, file_name: str, reason: str
    ) -> None:
        """上传被拒也要留痕（auditResult=failed）。"""
        self._audit(
            admin_id,
            ACTION_DOCUMENT_UPLOAD,
            "document",
            None,
            {"kbType": kb_type, "fileName": file_name, "reason": reason[:200]},
            result=AUDIT_FAILED,
        )

    def _require_document(self, document_id: str) -> dict[str, Any]:
        document = self._documents.get(document_id)
        if document is None:
            raise NotFoundException("资料不存在")
        return document

    def _safe_update(self, document_id: str, **fields: Any) -> None:
        try:
            self._documents.update(document_id, **fields)
        except Exception as exc:  # noqa: BLE001 - 兜底写失败只记日志
            logger.error(
                "event=kb_document_update_failed",
                document_id=document_id,
                error_type=type(exc).__name__,
            )

    def _warn_if_index_missing(self, kb_type: str) -> None:
        """生效版本的索引目录不在磁盘上时留一条 ERROR。

        这种状态下检索会显式空检索（底座也打 ERROR），但后台页面仍会显示
        「生效版本 vN / 已就绪」；这里补一条明确日志，免得以为一切正常。
        """
        try:
            status = self._search.active_index_status(kb_type)
        except SQLAlchemyError as exc:
            logger.error(
                "event=kb_active_index_check_failed",
                kb_type=kb_type,
                error_type=type(exc).__name__,
            )
            return
        if not status.get("available"):
            logger.error(
                "event=kb_active_index_unavailable",
                kb_type=kb_type,
                reason=str(status.get("reason") or ""),
                version_no=status.get("versionNo"),
            )

    def _version_index_status(self, kb_type: str, version_no: int) -> dict[str, Any]:
        """查某个版本的索引是否还在（查不到就当不可用，不放行切换）。"""
        try:
            return self._search.version_index_status(kb_type, version_no)
        except Exception as exc:  # noqa: BLE001 - 状态查不到时保守拒绝
            logger.error(
                "event=kb_version_index_check_failed",
                kb_type=kb_type,
                version_no=version_no,
                error_type=type(exc).__name__,
            )
        return {
            "available": False,
            "reason": "status_check_failed",
            "versionNo": version_no,
            "chunkCount": 0,
        }

    def _active_version_no(self, kb_type: str) -> int | None:
        _items, active_no = self.list_indexes(kb_type)
        return active_no

    @staticmethod
    def _validate_threshold(threshold: float) -> float:
        value = float(threshold)
        if value < 0 or value > 1:
            raise BusinessRuleViolationException("检索阈值必须在 0 到 1 之间")
        return value

    @staticmethod
    def _validate_top_k(top_k: int) -> int:
        value = int(top_k)
        if value < MIN_TOP_K or value > MAX_TOP_K:
            raise BusinessRuleViolationException(f"召回条数必须在 {MIN_TOP_K} 到 {MAX_TOP_K} 之间")
        return value

    def _audit(
        self,
        admin_id: str,
        action: str,
        target_type: str,
        target_id: str | None,
        detail: dict | None,
        result: str = AUDIT_SUCCESS,
    ) -> None:
        try:
            self._audits.write(
                admin_id=admin_id,
                action=action,
                target_type=target_type,
                target_id=target_id,
                result=result,
                detail=detail,
            )
        except Exception as exc:  # noqa: BLE001 - 审计写失败不能影响主流程，但要留痕
            logger.error(
                "event=admin_audit_write_failed",
                action=action,
                error_type=type(exc).__name__,
            )
