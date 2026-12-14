"""通过共享检索端口查 FAQ，并在交给模型前核验片段出处。"""

import re
from pathlib import Path

from contexts.sales_assistant.application.support_turn import FaqAnswer, SupportTurn
from contexts.sales_assistant.domain.direction import DirectionState
from contexts.sales_assistant.domain.reply_text import CONTACT_OPTION, UNCONFIRMED, answer_body
from contexts.sales_assistant.infrastructure.faq_corpus import PUBLISHED_FAQ, sales_faq_text
from shared.infrastructure.config import get_settings
from shared.infrastructure.retrieval.local_impl import LocalRetrievalImpl
from shared.infrastructure.retrieval.port import RetrievalPort

_FALLBACK = UNCONFIRMED + CONTACT_OPTION
_COLLECTION = "sales_faq"


def _read_faq(path: Path) -> str:
    if path == PUBLISHED_FAQ:
        return sales_faq_text()
    return path.read_text(encoding="utf-8-sig") if path.is_file() else ""


def _entry(source: str, title: str) -> str | None:
    if not title or "\n" in title or "\r" in title:
        return None
    pattern = rf"^## Q: {re.escape(title)}[ \t]*\nA:[ \t]*(.+?)(?=\n## |\Z)"
    matches = re.findall(pattern, source, re.MULTILINE | re.DOTALL)
    return matches[0].strip() if len(matches) == 1 else None


class _LocalFaqLookup:
    """支持游客直接点选 FAQ 标题，其余问题交给共享检索器。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.searcher = LocalRetrievalImpl(docs_dir=str(path.parent))

    def search(self, query: str, top_k: int, collection: str, threshold: float | None = None) -> list[dict]:
        title = query.strip()
        answer = _entry(_read_faq(self.path), title)
        if answer and collection == _COLLECTION and top_k > 0:
            return [
                {
                    "score": 1.0,
                    "text": answer,
                    "metadata": {"title": title, "sourcePath": self.path.as_posix()},
                }
            ]
        return self.searcher.search(query, top_k, collection, threshold)


class FaqAnswers:
    def __init__(
        self, retrieval: RetrievalPort, path: Path = PUBLISHED_FAQ,
        *, threshold: float | None = None,
    ) -> None:
        self.retrieval = retrieval
        self.path = path.resolve()
        self.threshold = get_settings().retrieval_threshold if threshold is None else threshold
        if not 0 <= self.threshold <= 1:
            raise ValueError("FAQ 阈值须在 0 至 1 之间")

    @classmethod
    def local(cls, *, threshold: float | None = None) -> "FaqAnswers":
        retrieval = _LocalFaqLookup(PUBLISHED_FAQ)
        return cls(retrieval, threshold=threshold)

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
        if excerpt.strip() not in {
            answer,
            f"A: {answer}",
            f"Q: {title}\nA: {answer}",
            f"## Q: {title}\nA: {answer}",
        }:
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
        if not candidates:
            return FaqAnswer(_FALLBACK)
        source = _read_faq(self.path)
        for _, hit in sorted(candidates, key=lambda item: item[0], reverse=True):
            verified = self._verify(hit, source)
            if verified:
                title, answer = verified
                if body := answer_body(answer):
                    return FaqAnswer(body, title)
        return FaqAnswer(_FALLBACK)
