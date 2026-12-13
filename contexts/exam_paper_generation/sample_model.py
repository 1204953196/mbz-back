"""按题型配额返回固定样例，供离线验收和测试使用。"""

import json
from collections.abc import Callable

from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult


def sample_rubric() -> list[dict]:
    """离线样例模拟模型返回完整评分维度。"""
    return [
        dict(
            name=name,
            max_score=0.5,
            condition="正确解释" + name,
            knowledge=name,
            common_error="遗漏" + name,
            equivalent="能用实例说明" + name,
        )
        for name in ("核心概念", "推导过程")
    ]


class SampleBatchModel(FakeLLMAdapter):
    """根据请求的题型和数量构造样例，并沿用 FakeLLM 的调用记录。"""

    def __init__(self, question_for: Callable[[int], dict]) -> None:
        super().__init__()
        self.question_for = question_for
        self._levels: dict[str, str] = {}
        self._answers: dict[str, list[int]] = {}
        self._serial = 0

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: str | None = None,
    ) -> LLMResult:
        record = super().chat(
            messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
        )
        payload = json.loads(messages[-1]["content"])
        if "items" in payload:
            reviews = [
                dict(
                    id=item["id"],
                    ok=True,
                    level=self._levels.get(item["stem"], "综合"),
                    indexes=self._answers.get(item["stem"], []),
                )
                for item in payload["items"]
            ]
            return record.model_copy(update={"content": json.dumps({"reviews": reviews})})
        material = payload.get("material") or []
        first_id = None
        if isinstance(material, list) and material:
            first = next((row for row in material if not row.get("contextOnly")), material[0])
            first_id = first.get("id")
        questions = [self.question_for(index).copy() for index in range(payload["count"])]
        for question in questions:
            if first_id and "sourceRefs" not in question:
                question["sourceRefs"] = [first_id]
            if "stem" in question:
                self._serial += 1
                question["stem"] = f"{question['stem']}#{self._serial}"
                self._levels[question["stem"]] = "综合"
            if "indexes" in question and "stem" in question:
                self._answers[question["stem"]] = question["indexes"]
            if "points" in question:
                question.setdefault("rubric", sample_rubric())
        content = json.dumps({"questions": questions}, ensure_ascii=False)
        return record.model_copy(update={"content": content})
