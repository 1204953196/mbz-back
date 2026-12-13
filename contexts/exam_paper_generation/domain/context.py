"""合并按课程顺序排列的教材。内部来源标识与模型可见内容严格分离。"""

import json
import os
import re
from dataclasses import dataclass
from hashlib import sha256

from contexts.exam_paper_generation.domain.material import FENCE
from shared.common.exception.base import ContentMissingException, LLMInvalidOutputException

OUTPUT = {"multi_choice": 500, "short_answer": 950, "scenario": 1400, "code_fill": 500}


def units(value: object) -> int:
    """以序列化 UTF-8 字节数保守估计输入预算，不依赖联网分词器。"""
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode())


@dataclass(frozen=True)
class Budget:
    window: int
    output: int
    reserve: int

    @classmethod
    def configured(cls):
        return cls(
            int(os.getenv("MBZ_GENERATION_CONTEXT_TOKENS", "65536")),
            int(os.getenv("MBZ_GENERATION_OUTPUT_TOKENS", "5120")),
            int(os.getenv("MBZ_GENERATION_RESERVE_TOKENS", "4096")),
        )

    def __post_init__(self):
        if self.reserve < 512 or self.output < 500 or self.room < 4096:
            raise ValueError("出题上下文或输出预算不足")

    @property
    def room(self):
        # 预留系统提示、题位、已有题干、审核载荷及输出空间。
        return self.window - self.reserve - self.output - 8192

    def capacity(self, kind, material):
        n = min(
            self.output // OUTPUT[kind],
            (self.window - self.reserve - 8192 - units(material)) // (4 * OUTPUT[kind]),
        )
        if n < 1:
            raise ContentMissingException("当前预算无法容纳该题型，请调整上下文或输出预算")
        return n

    def check(self, messages, limit):
        if limit > self.output or units(messages) + limit + self.reserve > self.window:
            raise LLMInvalidOutputException("请求超过上下文安全预算，未截断教材，未发卷")


def paragraphs(material, exam, limit, title_lengths=None):
    """偏移按清洗后正文或标题加摘要的 Unicode 字符计，跳过代码但不改变原文偏移。"""
    for number, (vid, body) in enumerate(material, 1):
        digest = sha256(body.encode()).hexdigest()
        source = f"S{number:03}"
        seq = 0
        cursor = 0
        for block in [*FENCE.finditer(body), None]:
            end = block.start() if block else len(body)
            while cursor < end:
                while cursor < end and body[cursor].isspace():
                    cursor += 1
                if cursor >= end:
                    break
                stop = body.find("\n", cursor, end)
                if stop < 0:
                    stop = end
                # 限制单段长度，超长段优先在句界、词界切开。
                bound = min(stop, cursor + min(limit // 6, 240))
                if bound < stop:
                    edges = list(re.finditer(r"[。！？；.!?;\s]", body[cursor:bound]))
                    if edges and edges[-1].end() >= (bound - cursor) // 2:
                        bound = cursor + edges[-1].end()
                seq += 1
                yield dict(
                    id=f"{source}-P{seq:04}",
                    text=body[cursor:bound],
                    start=cursor,
                    is_title=cursor < (title_lengths or {}).get(vid, 0),
                    video_id=vid,
                    source_type="title_summary" if exam else "courseDocument",
                    source_sha256=digest,
                )
                cursor = bound
            if block:
                cursor = block.end()


def public_material(rows):
    return [
        dict(id=r["id"], text=r["text"], **({"contextOnly": True} if r.get("is_title") else {})) for r in rows
    ]


def windows(material, exam, budget, title_lengths=None):
    # 限制审核载荷，最少保留单道主观题及审核的空间。
    limit = min(budget.room, budget.window - budget.reserve - 8192 - 4 * max(OUTPUT.values()))
    if limit < 2048:
        raise ContentMissingException("上下文预算不足以完整审核")
    groups = []
    used = 2
    for row in paragraphs(material, exam, limit, title_lengths):
        size = units(public_material([row])) + 1
        if not groups or used + size > limit:
            groups.append([])
            used = 2
        groups[-1].append(row)
        used += size
    return groups


class EvidenceError(ValueError):
    """只记录错误类型，禁止把模型返回的引用和原文写入日志。"""


def verify_refs(refs, rows, anchor=None):
    """用模型声明的片段编号取回原文。旧格式显式引文必须逐字通过，禁止纠错式回退。"""
    """仅信任本批来源表；模型不能自报业务 ID、位置或哈希。"""
    if not isinstance(refs, list) or not 1 <= len(refs) <= 6:
        raise EvidenceError("missing_or_excess_refs")
    allowed = {r["id"]: r for r in rows}
    verified = []
    seen = set()
    for ref in refs:
        if isinstance(ref, str):
            key = ref
            if key not in allowed:
                raise EvidenceError("unknown_ref")
            quote = allowed[key]["text"]
        elif isinstance(ref, dict) and set(ref) == {"id", "evidence"}:
            key, quote = ref["id"], ref["evidence"]
            if not isinstance(key, str) or key not in allowed:
                raise EvidenceError("unknown_ref")
            if not isinstance(quote, str):
                raise EvidenceError("malformed_ref")
        else:
            raise EvidenceError("malformed_ref")
        row = allowed[key]
        if (
            row["source_type"] == "courseDocument"
            and anchor in allowed
            and allowed[anchor]["source_type"] == "title_summary"
            and row["video_id"] != allowed[anchor]["video_id"]
        ):
            raise EvidenceError("unrelated_document")
        if row.get("is_title"):
            raise EvidenceError("title_as_evidence")
        quote = quote.strip()
        text = row["text"]
        if (
            not quote
            or len(quote) > 240
            or len(quote) < min(6, len(text.strip()))
            or quote not in text
            or (key, quote) in seen
            or not any(c.isalnum() for c in quote)
        ):
            raise EvidenceError("invalid_quote")
        seen.add((key, quote))
        start = row["start"] + text.index(quote)
        verified.append(
            dict(
                id=key,
                video_id=row["video_id"],
                source_sha256=row["source_sha256"],
                source_type=row["source_type"],
                start=start,
                end=start + len(quote),
                evidence=quote,
            )
        )
    if anchor is not None and not any(r["id"] == anchor for r in verified):
        raise EvidenceError("missing_anchor")
    return sorted(verified, key=lambda r: r["id"] != anchor)
