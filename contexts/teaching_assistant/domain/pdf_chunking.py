"""PDF 文本清洗与切块纯函数（向量化入库用）。

PDF 是幻灯片式文档，页面本身就是天然边界：
1. 先按页提取文本，清理页码、重复空白与项目符号；
2. 每页按段落/句子聚合成块，单块默认 800 字、相邻块 80 字重叠；
3. 每块保留 page / sourcePath，便于溯源到原 PDF。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from pydantic import BaseModel

_PAGE_NUMBER_RE = re.compile(r"^\s*(?:第\s*)?\d+\s*(?:页)?\s*$")
_LEADING_PAGE_NUMBER_RE = re.compile(r"^\d+\s+(?=\d+[.．、])")
_NUMBERED_HEADING_RE = re.compile(r"^\d+(?:[.．]\s?\d+)*[.．、]?\s+\S")
_WHITESPACE_RE = re.compile(r"[ \t\u3000]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；.!?])\s*")


class PdfChunk(BaseModel):
    """PDF 切块产物。"""

    chunk_id: str
    text: str
    chapter_id: str
    doc_id: str
    title: str
    heading_path: str
    page: int
    source_path: str

    def to_record(self) -> dict[str, Any]:
        """转成 chunks.jsonl 的一行（顶层字段 + 检索 metadata）。"""
        metadata = {
            "chunkId": self.chunk_id,
            "chapterId": self.chapter_id,
            "docId": self.doc_id,
            "title": self.title,
            "headingPath": self.heading_path,
            "page": self.page,
            "sourcePath": self.source_path,
        }
        return {
            "chunkId": self.chunk_id,
            "text": self.text,
            "headingPath": self.heading_path,
            "chapterId": self.chapter_id,
            "docId": self.doc_id,
            "title": self.title,
            "page": self.page,
            "sourcePath": self.source_path,
            "metadata": metadata,
        }


def stable_id(prefix: str, *parts: str) -> str:
    """确定性 ID：{prefix}_{12 位十六进制}。"""
    digest = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def clean_pdf_text(text: str) -> str:
    """清理 PDF 提取文本：页码、项目符号、多余空白。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\ufffd", "").replace("\x00", "")
    text = text.replace("\uf0b7", "-").replace("\uf0a7", "-").replace("\uf0d8", "-")
    lines: list[str] = []
    for raw in text.split("\n"):
        line = _WHITESPACE_RE.sub(" ", raw).strip()
        if _PAGE_NUMBER_RE.match(line):
            continue
        lines.append(line)
    text = "\n".join(lines)
    return _MULTI_NEWLINE_RE.sub("\n\n", text).strip()


def _split_units(text: str, *, max_chars: int) -> list[str]:
    """先按空行分段，超长段再按句号等切句。"""
    units: list[str] = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) <= max_chars:
            units.append(paragraph)
            continue
        for sentence in _SENTENCE_SPLIT_RE.split(paragraph):
            sentence = sentence.strip()
            if sentence:
                units.append(sentence)
    return units


def split_pdf_text(text: str, *, max_chars: int = 800, overlap: int = 80) -> list[str]:
    """把一页 PDF 文本切成带重叠的块。"""
    if max_chars <= 0:
        raise ValueError("max_chars 必须大于 0")
    if overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap 必须满足 0 <= overlap < max_chars")

    text = clean_pdf_text(text)
    if not text:
        return []

    units = _split_units(text, max_chars=max_chars)
    chunks: list[str] = []
    current = ""
    for unit in units:
        if len(unit) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            step = max_chars - overlap
            for start in range(0, len(unit), step):
                piece = unit[start : start + max_chars]
                if piece.strip():
                    chunks.append(piece)
            continue

        candidate = f"{current}\n{unit}" if current else unit
        if len(candidate) <= max_chars:
            current = candidate
            continue

        if current:
            chunks.append(current)
            # 默认只带 overlap 个字符；unit 本身很长时再缩小 overlap，保证新块不超限。
            overlap_text = current[-overlap:] if overlap > 0 else ""
            if len(overlap_text) + 1 + len(unit) > max_chars:
                available = max_chars - len(unit) - 1
                overlap_text = current[-available:] if available > 0 else ""
            current = f"{overlap_text}\n{unit}" if overlap_text else unit
        else:
            current = unit

    if current:
        chunks.append(current)
    return chunks


def _page_heading(text: str) -> str:
    """取页面标题：优先编号标题，其次第一条有效文本；跳过箭头/符号行。"""
    candidates: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        line = _LEADING_PAGE_NUMBER_RE.sub("", line)
        if len(line) < 4 or not re.search(r"[\u4e00-\u9fffA-Za-z0-9]", line):
            continue
        candidates.append(line)
    for line in candidates:
        if _NUMBERED_HEADING_RE.match(line):
            return line[:60]
    return candidates[0][:60] if candidates else ""


def chunk_pdf_page(
    *,
    text: str,
    page: int,
    source_path: str,
    title: str,
    doc_id: str,
    chapter_id: str,
    max_chars: int = 800,
    overlap: int = 80,
) -> list[PdfChunk]:
    """把一页 PDF 文本切成 PdfChunk 列表。"""
    cleaned = clean_pdf_text(text)
    pieces = split_pdf_text(cleaned, max_chars=max_chars, overlap=overlap)
    if not pieces:
        return []

    heading = _page_heading(cleaned)
    heading_path = f"第{page}页" + (f" > {heading}" if heading else "")
    chunks: list[PdfChunk] = []
    for index, piece in enumerate(pieces):
        chunks.append(
            PdfChunk(
                chunk_id=stable_id("chunk", source_path, str(page), str(index)),
                text=piece,
                chapter_id=chapter_id,
                doc_id=doc_id,
                title=title,
                heading_path=heading_path,
                page=page,
                source_path=source_path,
            )
        )
    return chunks
