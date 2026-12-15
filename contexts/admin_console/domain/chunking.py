"""切块纯函数（确定性、可单测；不依赖任何框架）。

口径（产品方案 §2.2）：上限 800 字、相邻块重叠 50 字、标题层级优先。
PDF 按页切（页是天然边界），Markdown / TXT 按标题层级切。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_WHITESPACE_RE = re.compile(r"[ \t\u3000]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_PAGE_NUMBER_RE = re.compile(r"^\s*(?:第\s*)?\d+\s*(?:页)?\s*$")
# PDF 提取常见垃圾符号：Wingdings 私用区字符、零宽空格、替换符/NUL、
# 制表符画出的表格边框。中文标点、箭头、圈字序号等有语义的符号保留。
_SPECIAL_SYMBOL_RE = re.compile(
    "[\x00\u200b\ufffd\u2500-\u257f"
    "\ue000-\uf8ff"
    "\U000F0000-\U000FFFFD\U00100000-\U0010FFFD]"
)


@dataclass(frozen=True)
class ChunkDraft:
    """切块产物（尚未落库，落库时再生成 chunkId）。"""

    text: str
    heading_path: str
    page_no: int | None
    seq: int


def clean_text(text: str) -> str:
    """清洗：去页码行与 PDF 特殊符号、折叠空白、压缩连续空行。"""
    if not text:
        return ""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = _SPECIAL_SYMBOL_RE.sub("", normalized)
    lines: list[str] = []
    for raw in normalized.split("\n"):
        line = _WHITESPACE_RE.sub(" ", raw).strip()
        if _PAGE_NUMBER_RE.match(line):
            continue
        lines.append(line)
    return _MULTI_NEWLINE_RE.sub("\n\n", "\n".join(lines)).strip()


def split_text(text: str, *, max_chars: int, overlap: int) -> list[str]:
    """把一段文本切成不超过 max_chars 的块，相邻块重叠 overlap 个字符。"""
    if max_chars <= 0:
        raise ValueError("max_chars 必须大于 0")
    if overlap < 0 or overlap >= max_chars:
        raise ValueError("overlap 必须满足 0 <= overlap < max_chars")
    cleaned = clean_text(text)
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    chunks: list[str] = []
    step = max_chars - overlap
    for start in range(0, len(cleaned), step):
        piece = cleaned[start : start + max_chars]
        if piece.strip():
            chunks.append(piece)
        if start + max_chars >= len(cleaned):
            break
    return chunks


def chunk_markdown(
    text: str,
    *,
    max_chars: int = 800,
    overlap: int = 50,
) -> list[ChunkDraft]:
    """按标题层级切块；标题路径用「>」连接。"""
    cleaned = clean_text(text)
    if not cleaned:
        return []

    lines = cleaned.split("\n")
    sections: list[tuple[str, list[str]]] = []
    stack: list[tuple[int, str]] = []
    buffer: list[str] = []
    current_path = ""

    for line in lines:
        matched = _HEADING_RE.match(line.strip())
        if matched:
            if buffer or current_path:
                sections.append((current_path, buffer))
                buffer = []
            level = len(matched.group(1))
            title = matched.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            current_path = " > ".join(item[1] for item in stack)
            continue
        buffer.append(line)

    if buffer or not sections:
        sections.append((current_path, buffer))

    drafts: list[ChunkDraft] = []
    seq = 0
    for heading_path, body in sections:
        body_text = "\n".join(body).strip()
        if not body_text:
            continue
        for piece in split_text(body_text, max_chars=max_chars, overlap=overlap):
            drafts.append(
                ChunkDraft(
                    text=piece,
                    heading_path=heading_path or "",
                    page_no=None,
                    seq=seq,
                )
            )
            seq += 1
    return drafts


def chunk_pages(
    pages: list[tuple[int, str]],
    *,
    max_chars: int = 800,
    overlap: int = 50,
) -> list[ChunkDraft]:
    """按页切块（PDF）；页码写进切片，便于溯源。"""
    drafts: list[ChunkDraft] = []
    seq = 0
    for page_no, page_text in pages:
        cleaned = clean_text(page_text)
        if not cleaned:
            continue
        heading = _page_heading(cleaned)
        heading_path = f"第{page_no}页" + (f" > {heading}" if heading else "")
        for piece in split_text(cleaned, max_chars=max_chars, overlap=overlap):
            drafts.append(
                ChunkDraft(
                    text=piece,
                    heading_path=heading_path,
                    page_no=page_no,
                    seq=seq,
                )
            )
            seq += 1
    return drafts


def _page_heading(text: str) -> str:
    """取页面标题：优先 Markdown 标题，其次第一条有效文本。"""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        matched = _HEADING_RE.match(stripped)
        if matched:
            return matched.group(2).strip()[:60]
        if len(stripped) >= 4 and re.search(r"[\u4e00-\u9fffA-Za-z0-9]", stripped):
            return stripped[:60]
    return ""
