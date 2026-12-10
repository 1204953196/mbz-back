"""切块规则纯函数单测（06 任务卡 §3）。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.chunking import split_markdown


def test_split_keeps_heading_hierarchy_and_fields():
    markdown = (
        "# 第1章 基础\n\n"
        "## 1.1 变量\n\n"
        "变量内容。\n\n"
        "### 1.1.1 短变量声明\n\n"
        "短变量声明只在函数体内可用。\n"
    )
    chunks = split_markdown(markdown, doc_id="doc_1", chapter_id="cha_1", title="Go 后端开发实战")
    paths = [chunk.heading_path for chunk in chunks]
    assert "第1章 基础" in paths
    assert "第1章 基础 > 1.1 变量" in paths
    assert "第1章 基础 > 1.1 变量 > 1.1.1 短变量声明" in paths
    assert all(chunk.doc_id == "doc_1" for chunk in chunks)
    assert all(chunk.chapter_id == "cha_1" for chunk in chunks)
    assert all(chunk.title == "Go 后端开发实战" for chunk in chunks)


def test_split_enforces_max_chars_and_overlap():
    body = "字" * 2000
    chunks = split_markdown(
        f"## 长章节\n\n{body}", doc_id="doc_1", chapter_id="cha_1", title="课程"
    )
    assert len(chunks) >= 3
    assert all(len(chunk.text) <= 800 for chunk in chunks)
    for previous, current in zip(chunks, chunks[1:], strict=False):
        assert previous.text[-50:] == current.text[:50]


def test_split_uses_title_when_no_heading():
    chunks = split_markdown("纯文本内容", doc_id="doc_1", chapter_id="cha_1", title="课程")
    assert len(chunks) == 1
    assert chunks[0].heading_path == "课程"


def test_split_empty_markdown_returns_empty_list():
    assert split_markdown("", doc_id="doc_1", chapter_id="cha_1") == []


def test_chunk_ids_are_deterministic():
    markdown = "# 标题\n\n正文"
    first = split_markdown(markdown, doc_id="doc_1", chapter_id="cha_1", title="课程")
    second = split_markdown(markdown, doc_id="doc_1", chapter_id="cha_1", title="课程")
    assert [chunk.chunk_id for chunk in first] == [chunk.chunk_id for chunk in second]
    assert all(chunk.chunk_id.startswith("chunk_") for chunk in first)


def test_code_block_is_preserved():
    markdown = "## 代码\n\n```go\nfmt.Println(1)\n```"
    chunks = split_markdown(markdown, doc_id="doc_1", chapter_id="cha_1", title="课程")
    assert chunks
    assert "```go" in chunks[0].text
