"""持久化非流式模型步骤，重启后只重新执行尚未保存的调用。"""

from collections.abc import Iterator

from contexts.self_practice.infrastructure.task_store import PracticeTasks, digest
from shared.infrastructure.llm.port import LLMPort, LLMResult


class CheckpointModel:
    def __init__(self, model: LLMPort, tasks: PracticeTasks, task: dict):
        self.model = model
        self.tasks = tasks
        self.task = task

    def chat(
        self,
        messages: list[dict],
        *,
        temperature: float = 0.7,
        max_tokens: int | None = None,
        response_format: str | None = None,
    ) -> LLMResult:
        options = dict(temperature=temperature, max_tokens=max_tokens, response_format=response_format)
        key = digest([messages, options])
        if (cached := self.tasks.checkpoint(self.task, key)) is not None:
            return LLMResult.model_validate(cached)
        result = self.model.chat(messages, **options)
        # 检查点只保留恢复所需字段，供应商原始响应和 HTTP 头不落库。
        self.tasks.checkpoint(self.task, key, result.model_dump(exclude={"raw"}))
        return result

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        raise NotImplementedError("练习任务仅支持非流式模型调用")
