"""通过共享检索端口查 FAQ，并在交给模型前核验片段出处。"""

import re
from pathlib import Path

from contexts.sales_assistant.application.support_turn import FaqAnswer, SupportTurn
from contexts.sales_assistant.domain.direction import DirectionState
from shared.common.exception.base import LLMUnavailableException
from shared.infrastructure.config import get_settings
from shared.infrastructure.llm.port import LLMPort, request_json
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl
from shared.infrastructure.retrieval.port import RetrievalPort

_FAQ_PATH = Path(__file__).resolve().parents[3] / "data" / "faq.md"
_FALLBACK = "现有 FAQ 无法确认这个问题。如果你愿意，可以留下联系方式，请老师帮你核实。"
_COLLECTION = "sales_faq"


def _entry(source: str, title: str) -> str | None:
    if not title or "\n" in title or "\r" in title:
        return None
    pattern = rf"^## Q: {re.escape(title)}[ \t]*\nA:[ \t]*(.+?)(?=\n## |\Z)"
    matches = re.findall(pattern, source, re.MULTILINE | re.DOTALL)
    return matches[0].strip() if len(matches) == 1 else None


class _LocalFaqLookup:
    """共享索引尚未生成时，支持游客直接点选 FAQ 标题。其余问题仍由共享检索器打分。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.searcher = LocalRetrievalImpl(docs_dir=str(path.parent))

    def search(self, query: str, top_k: int, collection: str, threshold: float | None = None) -> list[dict]:
        title = query.strip()
        answer = _entry(self.path.read_text(encoding="utf-8-sig"), title) if self.path.is_file() else None
        if answer and collection == _COLLECTION and top_k > 0:
            return [{
                "score": 1.0,
                "text": answer,
                "metadata": {"title": title, "sourcePath": self.path.as_posix()},
            }]
        return self.searcher.search(query, top_k, collection, threshold)


class FaqAnswers:
    def __init__(
        self, llm: LLMPort, retrieval: RetrievalPort, path: Path = _FAQ_PATH,
        *, threshold: float | None = None,
    ) -> None:
        self.llm = llm
        self.retrieval = retrieval
        self.path = path.resolve()
        self.threshold = get_settings().retrieval_threshold if threshold is None else threshold
        if not 0 <= self.threshold <= 1:
            raise ValueError("FAQ 阈值须在 0 至 1 之间")

    @classmethod
    def local(cls, llm: LLMPort, *, threshold: float | None = None) -> "FaqAnswers":
        has_chunks = Path(get_settings().chunks_file).is_file()
        retrieval = LocalRetrievalImpl() if has_chunks else _LocalFaqLookup(_FAQ_PATH)
        return cls(llm, retrieval, threshold=threshold)

    def __call__(self, turn: SupportTurn, state: DirectionState) -> str:
        return self.answer(turn.message)

    def _verify(self, hit: dict, source: str) -> tuple[str, str] | None:
        meta = hit.get("metadata")
        if not isinstance(meta, dict) or meta.get("collection", _COLLECTION) != _COLLECTION:
            return None
        path = meta.get("sourcePath")
        if path is not None and str(path).replace("\\", "/") not in {"data/faq.md", self.path.as_posix()}:
            return None
        heading = meta.get("headingPath") or meta.get("title")
        if not isinstance(heading, str) or not heading.strip() or "\n" in heading:
            return None
        title = heading.strip().removeprefix("Q:").strip()
        answer = _entry(source, title)
        excerpt = hit.get("text")
        if not isinstance(excerpt, str) or not answer:
            return None
        allowed = {answer, f"A: {answer}", f"Q: {title}\nA: {answer}", f"## Q: {title}\nA: {answer}"}
        if excerpt.strip() not in allowed:
            return None
        return title, answer

    def answer(self, query: str) -> str:
        return self._lookup(query).reply

    def resolve(self, turn: SupportTurn, state: DirectionState) -> FaqAnswer:
        return self._lookup(turn.message)

    def _lookup(self, query: str) -> FaqAnswer:
        hits = self.retrieval.search(query, top_k=5, collection=_COLLECTION, threshold=self.threshold)
        candidates = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            score = hit.get("score")
            if type(score) in (float, int) and 0 < score <= 1 and score >= self.threshold:
                candidates.append((score, hit))
        if not candidates or not self.path.is_file():
            return FaqAnswer(_FALLBACK)
        source = self.path.read_text(encoding="utf-8-sig")
        for _, hit in sorted(candidates, key=lambda item: item[0], reverse=True):
            verified = self._verify(hit, source)
            if verified:
                title, answer = verified
                break
        else:
            return FaqAnswer(_FALLBACK)

        messages = [
            {
                "role": "system",
                "content": (
                    "从给定 FAQ 的回答中选取能独立作答的完整原句，"
                    "保留条件与限定。只返回含 reply 的 JSON。"
                ),
            },
            {"role": "user", "content": f"{title}\n{answer}"},
        ]
        try:
            result = request_json(
                self.llm, messages, temperature=0, response_format="json_object", required_keys=["reply"]
            )
        except LLMUnavailableException:
            result = None
        reply = (result or {}).get("reply")
        # 保留上下文：只能选择从开头起的完整句子，以免丢掉资格条件或反转否定。
        if (
            not isinstance(reply, str)
            or not answer.startswith(reply)
            or not reply.endswith(("。", "！", "？"))
        ):
            reply = answer
        return FaqAnswer(f"{reply}\n来源：FAQ《{title}》", title)
