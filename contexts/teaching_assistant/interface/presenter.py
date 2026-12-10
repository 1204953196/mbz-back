"""HTTP 适配层：把领域结果转成 02 文档 §6.4 的 data 结构。"""

from __future__ import annotations

from typing import Any

from contexts.teaching_assistant.domain.models import AnswerResult


def to_payload(result: AnswerResult) -> dict[str, Any]:
    """输出 camelCase 的答疑响应 data。"""
    return {
        "answer": result.answer,
        "sources": [source.to_payload() for source in result.sources],
        "answered": result.answered,
    }
