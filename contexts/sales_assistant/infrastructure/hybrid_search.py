"""销售 FAQ 的关键词与语义召回，在同一候选集中合并后台已发布的片段。"""

import json
import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.domain.constants import RECOMMENDATION_RED_LINES
from contexts.sales_assistant.domain.contacts import redact_contacts
from contexts.sales_assistant.infrastructure.faq_corpus import REPLIES, canonical_topics, routing_catalog
from contexts.sales_assistant.infrastructure.kb_answers import KbAnswers
from contexts.sales_assistant.infrastructure.milvus import get_sales_vectors

_LIMIT = 5


@dataclass(frozen=True)
class Candidate:
    title: str
    score: float
    confident: bool
    # 只有后台资料需要携带本轮原片段。FAQ 仍按审核标题回读并逐字校验。
    excerpt: FaqAnswer | None = None


def _terms(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", unicodedata.normalize("NFKC", text).casefold())
    return {word[i:i + 2] for word in words for i in range(len(word) - 1)}


def _overlap(a: set[str], b: set[str]) -> float:
    return len(a & b) / max(1, len(a) * len(b)) ** 0.5


@lru_cache(maxsize=1)
def _catalog() -> dict[str, tuple[set[str], set[str], list[re.Pattern[str]]]]:
    topics = json.loads(REPLIES.with_name("keywords.json").read_text(encoding="utf-8"))
    if topics.keys() - routing_catalog().keys():
        raise ValueError("营销主题词引用了不存在的 FAQ")
    return {
        title: (_terms(title), _terms(scope), [re.compile(p) for p in topics.get(title, [])])
        for title, scope in canonical_topics().items()
    }


def topics(text: str) -> list[str]:
    """同组表达任选一个，各组需同时满足；按话题在原句中出现的顺序排列。"""
    key = re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text).casefold())
    found = []
    for title, (_, _, patterns) in _catalog().items():
        if patterns and all(p.search(key) for p in patterns):
            found.append((patterns[0].search(key).start(), title))
    return [title for _, title in sorted(found)]


def _vectors(question: str) -> dict[str, float]:
    hits = get_sales_vectors().search(question, top_k=2 * len(_catalog()), collection="sales_faq")
    scores = {}
    for hit in hits:
        title = hit["metadata"]["title"]
        scores[title] = max(scores.get(title, 0.0), hit["score"])
    return scores


def rank(
    question: str, *, kb: KbAnswers | None, preferred: tuple[str, ...] = (), prior: tuple[str, ...] = (),
) -> list[Candidate]:
    """合并关键词、向量和上文。排序分只用于候选排序，直答另外要求有明确证据。"""
    text = redact_contacts(question)
    terms = _terms(text)
    matched = topics(text)
    vectors = _vectors(text)
    results = []
    for title, (name, scope, _) in _catalog().items():
        semantic = max(0.0, vectors.get(title, 0.0))
        lexical = max(_overlap(terms, name), _overlap(terms, scope))
        topic = title in matched
        score = 0.68 * semantic + 0.32 * lexical
        if topic:
            score = 0.75 + 0.23 * score
        if title in prior:
            score += 0.12
        if title in preferred:
            score = 1.2 - 0.01 * preferred.index(title)
        strong = semantic >= 0.80 or (semantic >= 0.69 and lexical >= 0.12)
        if score >= 0.09:
            results.append(Candidate(title, score, topic or strong or title in preferred))

    seen = set()
    for answer in kb.candidates(text) if kb else ():
        # 只接纳可追溯、可展示的片段，不让上传资料伪装成审核 FAQ。
        if not answer.title or answer.title in routing_catalog() or not answer.source_ref:
            continue
        if answer.reply in seen or RECOMMENDATION_RED_LINES.search(answer.reply):
            continue
        seen.add(answer.reply)
        similarity = answer.source_ref["score"]
        overlap = max(_overlap(terms, _terms(answer.title)), _overlap(terms, _terms(answer.reply)))
        score = 0.68 * similarity + 0.32 * overlap
        strong = similarity >= 0.65 and overlap >= 0.12
        results.append(Candidate(answer.title, score, strong, answer))
    ranked = {}
    for hit in sorted(results, key=lambda match: match.score, reverse=True):
        # 同一文档可能有多个命中，保留重排后最相关的片段，编号与正文一一对应。
        ranked.setdefault(hit.title, hit)
        if len(ranked) == _LIMIT:
            break
    return list(ranked.values())


def best_answer(hits: list[Candidate]) -> Candidate | None:
    if not hits or not hits[0].confident:
        return None
    if len(hits) > 1 and hits[0].score < 1 and hits[0].score - hits[1].score < 0.045:
        return None
    return hits[0]
