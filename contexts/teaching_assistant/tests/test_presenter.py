"""HTTP 适配层输出 camelCase，与 02 文档 §6.4 一致。"""

from __future__ import annotations

from contexts.teaching_assistant.domain.models import AnswerResult, SourceRef
from contexts.teaching_assistant.interface.presenter import to_payload


def test_to_payload_uses_camel_case_source_fields():
    result = AnswerResult(
        answer="答案",
        sources=[
            SourceRef(
                chapter_id="cha_1",
                title="并发",
                heading_path="第2章 > goroutine",
                text="goroutine 是轻量级并发单元。",
                score=0.82,
            )
        ],
        answered=True,
    )
    payload = to_payload(result)
    assert payload["answer"] == "答案"
    assert payload["answered"] is True
    assert payload["sources"][0] == {
        "chapterId": "cha_1",
        "title": "并发",
        "headingPath": "第2章 > goroutine",
        "text": "goroutine 是轻量级并发单元。",
        "score": 0.82,
    }
