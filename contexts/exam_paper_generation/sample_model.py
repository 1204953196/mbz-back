"""按题位返回固定样例，供离线验收和测试使用。"""

import json
from collections.abc import Callable

from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult


class SampleBatchModel(FakeLLMAdapter):
    """根据请求的题位构造一批样例，并沿用 FakeLLM 的调用记录。"""

    def __init__(self, question_for: Callable[[int], dict]) -> None:
        super().__init__()
        self.question_for = question_for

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
        slots = json.loads(messages[-1]["content"])["slots"]
        content = json.dumps({"questions": [self.question_for(slot) for slot in slots]}, ensure_ascii=False)
        return record.model_copy(update={"content": content})
