"""切块纯函数单测（确定性，无外部依赖）。"""

from __future__ import annotations

import pytest

from contexts.admin_console.domain.chunking import (
    chunk_markdown,
    chunk_pages,
    clean_text,
    split_text,
)


def test_clean_text_removes_page_numbers_and_collapses_blank_lines():
    assert clean_text("标题\n\n\n\n正文\n第 3 页") == "标题\n\n正文"


def test_clean_text_removes_pdf_garbage_symbols_but_keeps_meaningful_ones():
    raw = (
        "知识点\uf0b2\n"
        "┌─┬─┐\n"
        "│值│\n"
        "A\u200b→B ↓ C\n"
        "序号①②③，正确率≈30%\n"
        "乱码\ufffd\x00结束"
    )
    cleaned = clean_text(raw)
    assert not any(ch in cleaned for ch in "\uf0b2┌─┬─┐│\u200b\ufffd\x00")
    # 有语义的符号保留
    assert "→" in cleaned and "↓" in cleaned
    assert "①②③" in cleaned
    assert "≈30%" in cleaned


def test_chunks_inherit_special_symbol_cleaning():
    markdown_drafts = chunk_markdown(
        "# 标题\n\n正文\uf0b2 ─→ 保留①", max_chars=800, overlap=50
    )
    assert markdown_drafts
    assert all("\uf0b2" not in d.text and "─" not in d.text for d in markdown_drafts)
    assert all("→" in d.text and "①" in d.text for d in markdown_drafts)

    page_drafts = chunk_pages([(1, "正文\uf0b2 │↓②")], max_chars=800, overlap=50)
    assert page_drafts
    assert all("\uf0b2" not in d.text and "│" not in d.text for d in page_drafts)
    assert all("↓" in d.text and "②" in d.text for d in page_drafts)


def test_split_text_respects_max_chars_and_overlap():
    text = "甲" * 50
    pieces = split_text(text, max_chars=20, overlap=5)
    assert len(pieces) == 3
    assert all(len(piece) <= 20 for piece in pieces)
    # 相邻块有重叠
    assert pieces[0][-5:] == pieces[1][:5]


def test_split_text_rejects_invalid_parameters():
    with pytest.raises(ValueError):
        split_text("x", max_chars=0, overlap=0)
    with pytest.raises(ValueError):
        split_text("x", max_chars=10, overlap=10)


def test_chunk_markdown_keeps_heading_path():
    text = "# 一级\n\n正文一\n\n## 二级\n\n正文二"
    drafts = chunk_markdown(text, max_chars=800, overlap=50)
    assert len(drafts) >= 2
    assert drafts[0].heading_path == "一级"
    assert drafts[1].heading_path == "一级 > 二级"
    assert [draft.seq for draft in drafts] == list(range(len(drafts)))


def test_chunk_pages_records_page_number():
    pages = [(1, "# 标题\n\n第一页内容"), (2, "第二页内容")]
    drafts = chunk_pages(pages, max_chars=800, overlap=50)
    assert drafts[0].page_no == 1
    assert drafts[0].heading_path.startswith("第1页")
    assert drafts[-1].page_no == 2


def test_chunk_markdown_returns_empty_for_blank_text():
    assert chunk_markdown("   \n\n  ") == []
