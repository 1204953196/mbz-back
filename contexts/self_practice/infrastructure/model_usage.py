"""按一次请求或一次任务领取统计练习模型开销，不记录教材、作答或响应正文。"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from threading import Event, Lock
from time import monotonic

from contexts.self_practice.infrastructure.capacity import permit
from shared.common.exception.base import AppException, LLMUnavailableException
from shared.infrastructure.llm.call_budget import DeepSeekBudgetExhausted
from shared.infrastructure.llm.port import LLMPort, LLMResult
from shared.infrastructure.observability.logging import get_logger

logger = get_logger(__name__)


@dataclass
class Counters:
    calls: int = 0
    failed: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    missing_usage: int = 0
    call_ms: int = 0


class MeteredModel:
    def __init__(self, model: LLMPort, bind=None, stage="generate", *, stopped: Event, review=False):
        self.bind = bind
        self.stage = stage
        self.model = model
        self.lock = Lock()
        self.counts = Counters()
        self.stopped = stopped
        self.review = review

    def _check_available(self) -> None:
        if not self.stopped.is_set():
            return
        # 保留练习审核中断的专用策略。生成和批改的账户错误不能当作题目无效重试。
        if self.review:
            raise LLMUnavailableException()
        raise AppException("模型服务暂不可用，请联系管理员后重试", code=LLMUnavailableException.code)

    def chat(self, messages: list[dict], **options) -> LLMResult:
        self._check_available()
        started = monotonic()
        result = None
        attempted = False
        try:
            with permit(self.bind, self.stage):
                self._check_available()
                attempted = True
                try:
                    result = self.model.chat(messages, **options)
                except LLMUnavailableException as error:
                    # 共享适配器以原始 HTTPStatusError 为 cause。只读取状态码，不解析错误正文。
                    status = getattr(getattr(error.__cause__, "response", None), "status_code", None)
                    if status in (401, 402) or isinstance(error, DeepSeekBudgetExhausted):
                        self.stopped.set()
                        logger.warning("practice_provider_blocked", status=status or "local_limit")
                        self._check_available()
                    raise
            return result
        finally:
            if attempted:
                self._record(result, round((monotonic() - started) * 1000))

    def _record(self, result: LLMResult | None, elapsed: int) -> None:
        with self.lock:
            c = self.counts
            c.calls += 1
            c.call_ms += elapsed
            if result is None:
                c.failed += 1
            else:
                c.prompt_tokens += result.prompt_tokens
                c.completion_tokens += result.completion_tokens
                total = result.total_tokens or result.prompt_tokens + result.completion_tokens
                c.total_tokens += total
                c.missing_usage += int(total == 0)

    def stream(self, messages: list[dict], *, temperature: float = 0.7) -> Iterator[str]:
        raise NotImplementedError("练习工作流仅使用非流式调用")


class PracticeUsage:
    def __init__(self, model: LLMPort, bind=None):
        stopped = Event()
        self.generate = MeteredModel(model, bind, stopped=stopped)
        self.review = MeteredModel(model, bind, stopped=stopped, review=True)
        self.grade = MeteredModel(model, bind, "grade", stopped=stopped)

    def snapshot(self) -> dict:
        stages = {name: asdict(meter.counts) for name, meter in vars(self).items()}
        total = {field: sum(s[field] for s in stages.values()) for field in asdict(Counters())}
        return dict(stages=stages, **total, failure_rate=total["failed"] / max(1, total["calls"]))


@contextmanager
def measure_model(model: LLMPort, *, bind=None, **metadata) -> Iterator[PracticeUsage]:
    usage = PracticeUsage(model, bind)
    started = monotonic()
    try:
        yield usage
    finally:
        snapshot = usage.snapshot()
        if snapshot["calls"] or "task_id" in metadata:
            logger.info(
                "practice_model_usage",
                **metadata,
                elapsed_ms=round((monotonic() - started) * 1000),
                **snapshot,
            )
