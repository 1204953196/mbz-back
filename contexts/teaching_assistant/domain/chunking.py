"""Markdown 切块纯函数（06 任务卡 §3）。

规则：
1. 按 # / ## / ### 标题层级切分，保留 headingPath；
2. 单块上限 800 字；
3. 相邻块 50 字重叠；
4. 每块含 chunkId / text / headingPath / chapterId / docId / title。

本模块只依赖标准库 + pydantic，禁止 import shared.infrastructure。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from contexts.teaching_assistant.domain.constants import CHUNK_MAX_CHARS, CHUNK_OVERLAP_CHARS
from contexts.teaching_assistant.domain.models import Chunk

_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*$", re.MULTILINE)
_FALLBACK_HEADING = "正文"


@dataclass(frozen=True)
class _Heading:
    level: int
    text: str
    start: int
    end: int


def _stable_chunk_id(*parts: str) -> str:
    """确定性 chunkId（可复现，不使用随机数）。"""
    digest = hashlib.md5("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return f"chunk_{digest}"


def _normalize_title(title: str | None, headings: list[_Heading], doc_id: str) -> str:
    if title and title.strip():
        return title.strip()
    for heading in headings:
        if heading.level == 1:
            return heading.text
    return doc_id


def _split_text(text: str, *, max_chars: int, overlap: int) -> list[str]:
    """按字符窗口切分，窗口之间保留 overlap 个字符。"""
    if max_chars <= 0:
        raise ValueError("max_chars 必须大于 0")
    if overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap 必须满足 0 <= overlap < max_chars")
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    pieces: list[str] = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        piece = text[start:end]
        if piece.strip():
            pieces.append(piece)
        if end >= len(text):
            break
        start = end - overlap
    return pieces


def split_markdown(
    markdown: str,
    *,
    doc_id: str,
    chapter_id: str,
    title: str | None = None,
    max_chars: int = CHUNK_MAX_CHARS,
    overlap: int = CHUNK_OVERLAP_CHARS,
) -> list[Chunk]:
    """把 Markdown 切成带层级路径的块。

    Args:
        markdown: 原始 Markdown。
        doc_id: 文档 ID（外部透传或脚本生成）。
        chapter_id: 章节 ID（外部透传或脚本生成）。
        title: 文档标题；缺省取一级标题，再缺省用 doc_id。
        max_chars: 单块上限，默认 800。
        overlap: 相邻块重叠字符数，默认 50。

    Returns:
        按文档顺序排列的切块列表。
    """
    if not markdown:
        return []

    headings = [
        _Heading(
            level=len(match.group(1)),
            text=match.group(2).strip(),
            start=match.start(),
            end=match.end(),
        )
        for match in _HEADING_RE.finditer(markdown)
    ]
    document_title = _normalize_title(title, headings, doc_id)
    chunks: list[Chunk] = []

    def append_section(section_text: str, heading_path: str) -> None:
        if not section_text.strip():
            return
        for piece in _split_text(section_text, max_chars=max_chars, overlap=overlap):
            index = len(chunks)
            chunk_id = _stable_chunk_id(doc_id, chapter_id, heading_path, str(index))
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    text=piece,
                    heading_path=heading_path or document_title or _FALLBACK_HEADING,
                    chapter_id=chapter_id,
                    doc_id=doc_id,
                    title=document_title,
                )
            )

    # 第一个标题之前的内容（前言）
    first_start = headings[0].start if headings else len(markdown)
    if first_start > 0:
        append_section(markdown[:first_start], document_title or _FALLBACK_HEADING)

    stack: list[_Heading] = []
    for index, heading in enumerate(headings):
        while stack and stack[-1].level >= heading.level:
            stack.pop()
        stack.append(heading)
        section_end = headings[index + 1].start if index + 1 < len(headings) else len(markdown)
        heading_path = " > ".join(item.text for item in stack)
        append_section(markdown[heading.start:section_end], heading_path)

    return chunks
