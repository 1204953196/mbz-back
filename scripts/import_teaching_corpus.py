"""把课程语料迁进助教资料库（teaching_kb）。

背景：智能助教原先用组员3 的私有 PDF 索引
（contexts/teaching_assistant/docs/vector_index）作语料。后台资料库建起来后，
检索统一走 shared 的 RetrievalPort（D-19：按「集合 + active 版本」加载）。
两套语料各答各的：一旦后台发布 teaching_kb 版本，助教就会改用后台语料，
整批课程语料被换掉，且没有任何提示。

这个脚本把仓库里已有的课程 PDF（contexts/teaching_assistant/docs/pdfs/*.pdf）
按**后台入库管线**（上传 → 解析切块 → 提审 → 向量化建库）迁进 teaching_kb。
迁完之后 teaching_kb 就是唯一语料来源，课程资料同时可在后台页面上维护。

用法（仓库根目录）：
    .venv\\Scripts\\python.exe -m scripts.import_teaching_corpus

前置条件：
- 已执行 alembic upgrade head；
- 已有可用管理员账号（没有就先执行 python -m scripts.seed_admin）。

约定：
- 幂等：同名资料已存在则跳过，不会重复建库；
- 每次审核通过都会重建该库索引（7 个文件，约几十秒）。
"""

from __future__ import annotations

import time
from pathlib import Path

from sqlalchemy import select

from contexts.admin_console.interface.dependencies import get_kb_service
from shared.infrastructure.db.models.admin import AdminUser
from shared.infrastructure.db.session import get_session_factory
from shared.infrastructure.observability.logging import configure_logging, get_logger

#: 目标资料库（智能助教库）
KB_TYPE = "teaching"

#: 课程 PDF 源目录（仓库内已有，git 跟踪）
PDF_DIR = (
    Path(__file__).resolve().parents[1]
    / "contexts"
    / "teaching_assistant"
    / "docs"
    / "pdfs"
)

#: 任务终态
_TERMINAL = {"succeeded", "failed"}


def _admin_id() -> str:
    """取一个可用管理员账号（审计要归属到真实操作人）。"""
    with get_session_factory()() as session:
        admin_id = session.scalar(
            select(AdminUser.id).where(AdminUser.is_active.is_(True)).limit(1)
        )
    if not admin_id:
        raise SystemExit(
            "没有可用管理员账号：请先执行 python -m scripts.seed_admin --username admin"
        )
    return str(admin_id)


def _wait(service, task_id: str, label: str) -> None:
    """等异步任务跑完；失败直接中止，不留半截状态。"""
    while True:
        state = service.task(task_id)
        if state.status in _TERMINAL:
            if state.status == "failed":
                raise SystemExit(f"{label} 失败：{state.error_message}")
            return
        time.sleep(0.5)


def main() -> int:
    configure_logging("INFO")
    logger = get_logger(__name__)

    if not PDF_DIR.is_dir():
        raise SystemExit(f"课程 PDF 目录不存在：{PDF_DIR}")
    pdfs = sorted(PDF_DIR.glob("*.pdf"))
    if not pdfs:
        raise SystemExit(f"课程 PDF 目录里没有 PDF：{PDF_DIR}")

    service = get_kb_service()
    admin_id = _admin_id()
    existing = {
        str(item["file_name"])
        for item in service.list_documents(kb_type=KB_TYPE, page=1, page_size=100)[0]
    }

    for pdf in pdfs:
        if pdf.name in existing:
            logger.info("event=teaching_corpus_skipped", file_name=pdf.name)
            continue
        result = service.upload(
            admin_id=admin_id,
            kb_type=KB_TYPE,
            title=pdf.stem,
            file_name=pdf.name,
            file_ext="pdf",
            content=pdf.read_bytes(),
        )
        _wait(service, result.task_id, f"{pdf.name} 解析切块")
        service.submit(admin_id=admin_id, document_id=result.document_id)
        review = service.review(
            admin_id=admin_id,
            document_id=result.document_id,
            action="approve",
            comment="课程语料迁入助教资料库",
        )
        if review.task_id:
            _wait(service, review.task_id, f"{pdf.name} 向量化建库")
        logger.info(
            "event=teaching_corpus_imported",
            file_name=pdf.name,
            document_id=result.document_id,
        )

    _items, active_no = service.list_indexes(KB_TYPE)
    print(f"迁库完成：teaching_kb 当前生效版本 v{active_no}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
