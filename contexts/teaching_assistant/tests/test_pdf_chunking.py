"""PDF 清洗与切块纯函数测试。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.pdf_chunking import (
    chunk_pdf_page,
    clean_pdf_text,
    split_pdf_text,
)


def test_clean_removes_page_numbers_and_normalizes_bullets():
    raw = "1\n\uf0b7 第一点\r\n  \r\n2\n第二点\n"
    assert clean_pdf_text(raw) == "- 第一点\n\n第二点"


def test_split_long_text_respects_limit_and_overlap():
    text = "字" * 2000
    chunks = split_pdf_text(text, max_chars=800, overlap=80)
    assert len(chunks) >= 3
    assert all(len(chunk) <= 800 for chunk in chunks)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert previous[-80:] == current[:80]


def test_split_many_short_units_does_not_duplicate_large_context():
    text = "\n\n".join(["这是一个短句子。" * 5 for _ in range(20)])
    chunks = split_pdf_text(text, max_chars=800, overlap=80)
    assert all(len(chunk) <= 800 for chunk in chunks)
    # 总输出约等于原文 + 每块最多 80 字重叠，不应出现成倍膨胀
    assert sum(len(chunk) for chunk in chunks) <= len(text) + 80 * len(chunks)


def test_split_empty_text_returns_empty():
    assert split_pdf_text("   \n\n  ", max_chars=800, overlap=80) == []


def test_chunk_pdf_page_keeps_page_and_source_metadata():
    text = "# 知识图谱\n\n知识图谱用于表示实体与关系。"
    chunks = chunk_pdf_page(
        text=text,
        page=3,
        source_path="contexts/teaching_assistant/docs/pdfs/demo.pdf",
        title="demo",
        doc_id="doc_1",
        chapter_id="cha_1",
    )
    assert len(chunks) == 1
    chunk = chunks[0]
    assert chunk.page == 3
    assert chunk.doc_id == "doc_1"
    assert chunk.chapter_id == "cha_1"
    assert chunk.source_path.endswith("demo.pdf")
    assert chunk.heading_path.startswith("第3页")

    record = chunk.to_record()
    assert record["metadata"]["page"] == 3
    assert record["metadata"]["sourcePath"].endswith("demo.pdf")
    assert record["metadata"]["chapterId"] == "cha_1"


def test_chunk_heading_skips_symbol_only_lines():
    chunks = chunk_pdf_page(
        text="↓\n用户自己阅读\n知识图谱可以解决知识碎片化。",
        page=5,
        source_path="demo.pdf",
        title="demo",
        doc_id="doc_1",
        chapter_id="cha_1",
    )
    assert "用户自己阅读" in chunks[0].heading_path
    assert "↓" not in chunks[0].heading_path


def test_chunk_heading_prefers_numbered_title():
    chunks = chunk_pdf_page(
        text="亲属/社会关系：如表兄\n1.6 基本概念\n知识图谱包含狭义和广义两个层面。",
        page=6,
        source_path="demo.pdf",
        title="demo",
        doc_id="doc_1",
        chapter_id="cha_1",
    )
    assert "1.6 基本概念" in chunks[0].heading_path


def test_chunk_ids_are_deterministic():
    kwargs = {
        "text": "内容",
        "page": 1,
        "source_path": "demo.pdf",
        "title": "demo",
        "doc_id": "doc_1",
        "chapter_id": "cha_1",
    }
    first = chunk_pdf_page(**kwargs)
    second = chunk_pdf_page(**kwargs)
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
