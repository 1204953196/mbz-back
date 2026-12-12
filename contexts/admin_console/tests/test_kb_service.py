"""资料库用例单测（假端口，不碰 DB / 网络 / 真实模型）。"""

from __future__ import annotations

import pytest

from contexts.admin_console.application.kb_service import KnowledgeBaseService
from contexts.admin_console.domain.constants import (
    STATUS_CHUNKED,
    STATUS_PENDING_REVIEW,
    STATUS_PUBLISHED,
    STATUS_REJECTED,
)
from shared.common.exception.base import (
    BusinessRuleViolationException,
    ConflictException,
    NotFoundException,
)


def _service(fakes):
    return KnowledgeBaseService(
        documents=fakes["documents"],
        chunks=fakes["chunks"],
        versions=fakes["versions"],
        settings=fakes["settings"],
        audits=fakes["audits"],
        users=fakes["users"],
        storage=fakes["storage"],
        parser=fakes["parser"],
        embedder_factory=lambda: fakes["embedder"],
        index_builder=fakes["index_builder"],
        tasks=fakes["tasks"],
        runner=fakes["runner"],
        search=fakes["search"],
    )


def _upload(fakes, kb_type="sales", title="营销话术手册"):
    service = _service(fakes)
    return service, service.upload(
        admin_id="adm_000000000001",
        kb_type=kb_type,
        title=title,
        file_name="handbook.md",
        file_ext="md",
        content=b"# title\n\nbody",
    )


def test_upload_creates_document_and_chunks(fakes):
    service, result = _upload(fakes)
    document = fakes["documents"].get(result.document_id)
    assert document["status"] == STATUS_CHUNKED
    assert document["chunk_count"] > 0
    assert fakes["chunks"].count_by_document(result.document_id) > 0
    task = fakes["tasks"].get(result.task_id)
    assert task.status == "succeeded"
    assert any(entry["action"] == "document.upload" for entry in fakes["audits"].entries)


def test_upload_rejects_unsupported_format(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException):
        service.upload(
            admin_id="adm_000000000001",
            kb_type="sales",
            title="x",
            file_name="a.docx",
            file_ext="docx",
            content=b"x",
        )


def test_upload_rejects_oversized_file(fakes):
    service = _service(fakes)
    service._max_file_size = 10
    with pytest.raises(BusinessRuleViolationException):
        service.upload(
            admin_id="adm_000000000001",
            kb_type="sales",
            title="x",
            file_name="a.txt",
            file_ext="txt",
            content=b"x" * 11,
        )


def test_submit_then_approve_publishes_and_builds_index(fakes):
    service, result = _upload(fakes)
    submitted = service.submit(admin_id="adm_000000000001", document_id=result.document_id)
    assert submitted.status == STATUS_PENDING_REVIEW

    reviewed = service.review(
        admin_id="adm_000000000002",
        document_id=result.document_id,
        action="approve",
        comment="内容核对通过",
    )
    assert reviewed.status == "embedding"
    document = fakes["documents"].get(result.document_id)
    assert document["status"] == STATUS_PUBLISHED

    items, active_no = service.list_indexes("sales")
    assert len(items) == 1
    assert active_no == items[0]["version_no"]
    assert items[0]["is_active"] is True
    assert fakes["index_builder"].calls[0]["count"] > 0
    # 回归：索引版本必须带 built_at，契约要求该列非空；
    # 漏写会让 kb_index_versions 插入报 NOT NULL 失败，建库任务直接 failed。
    assert items[0]["built_at"] is not None


def test_reject_requires_comment(fakes):
    service, result = _upload(fakes)
    service.submit(admin_id="adm_000000000001", document_id=result.document_id)
    with pytest.raises(BusinessRuleViolationException):
        service.review(
            admin_id="adm_000000000002",
            document_id=result.document_id,
            action="reject",
            comment="  ",
        )


def test_reject_moves_document_to_rejected(fakes):
    service, result = _upload(fakes)
    service.submit(admin_id="adm_000000000001", document_id=result.document_id)
    service.review(
        admin_id="adm_000000000002",
        document_id=result.document_id,
        action="reject",
        comment="价格口径不对",
    )
    document = fakes["documents"].get(result.document_id)
    assert document["status"] == STATUS_REJECTED
    assert document["review_comment"] == "价格口径不对"


def test_illegal_transition_raises_conflict(fakes):
    service, result = _upload(fakes)
    with pytest.raises(ConflictException):
        service.review(
            admin_id="adm_000000000002",
            document_id=result.document_id,
            action="approve",
        )


def test_missing_document_raises_not_found(fakes):
    service = _service(fakes)
    with pytest.raises(NotFoundException):
        service.get_document("kbd_missing")


def test_delete_removes_document(fakes):
    service, result = _upload(fakes)
    service.delete_document(admin_id="adm_000000000001", document_id=result.document_id)
    assert fakes["documents"].get(result.document_id) is None


def test_update_chunk_requires_chunked_status(fakes):
    service, result = _upload(fakes)
    chunks, _total = service.list_chunks(result.document_id)
    chunk_id = chunks[0]["id"]
    updated = service.update_chunk(
        admin_id="adm_000000000001", chunk_id=chunk_id, text="改过的正文"
    )
    assert updated["text"] == "改过的正文"
    assert updated["char_count"] == len("改过的正文")


def test_settings_validation_rejects_out_of_range(fakes):
    service = _service(fakes)
    with pytest.raises(BusinessRuleViolationException):
        service.update_settings(
            admin_id="adm_000000000001", kb_type="sales", threshold=1.5, top_k=5
        )
    with pytest.raises(BusinessRuleViolationException):
        service.update_settings(
            admin_id="adm_000000000001", kb_type="sales", threshold=0.3, top_k=99
        )


def test_settings_round_trip(fakes):
    service = _service(fakes)
    saved = service.update_settings(
        admin_id="adm_000000000001", kb_type="sales", threshold=0.42, top_k=8
    )
    assert saved["threshold"] == 0.42
    assert saved["topK"] == 8
    assert service.get_settings("sales")["topK"] == 8


def test_search_test_marks_passed_by_threshold(fakes):
    fakes["search"].hits = [
        {
            "chunkId": "kbc_1",
            "documentId": "kbd_1",
            "title": "话术手册",
            "headingPath": "价格",
            "pageNo": None,
            "text": "可以开发票",
            "score": 0.62,
            "metadata": {},
        },
        {
            "chunkId": "kbc_2",
            "documentId": "kbd_1",
            "title": "话术手册",
            "headingPath": "课时",
            "pageNo": None,
            "text": "共 12 课时",
            "score": 0.10,
            "metadata": {},
        },
    ]
    service = _service(fakes)
    result = service.search_test(kb_type="sales", query="能开发票吗", top_k=5, threshold=0.35)
    assert len(result["hits"]) == 2
    assert result["hits"][0].passed is True
    assert result["hits"][1].passed is False
    assert result["threshold"] == 0.35
    # 检索测试用的是该库的集合名
    assert fakes["search"].calls[-1][2] == "sales_kb"
