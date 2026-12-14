"""营销侧 kb 向量通道（D-20 双通道的第二条）。

已审核 FAQ 直答优先（逐字校验不动）；FAQ 未命中再走 sales_kb 向量检索。
命中为空时沿用营销侧既有兜底话术，**不编造**。

红线：kb 通道命中的是运营上传的资料，内容仍受 05 任务卡 §2.1 话术红线约束
（不得展示课时与价格、不得编造），审核环节负责把住红线。
"""

from __future__ import annotations

from math import isfinite
from typing import Any

from contexts.sales_assistant.application.support_turn import FaqAnswer
from contexts.sales_assistant.domain.reply_text import CONTACT_OPTION, UNCONFIRMED, answer_body
from shared.infrastructure.retrieval.port import RetrievalPort

_FALLBACK = UNCONFIRMED + CONTACT_OPTION

#: 营销知识库的检索集合（D-19）
_COLLECTION = "sales_kb"


class KbAnswers:
    """从知识库向量索引里取营销口径答案。"""

    def __init__(
        self,
        retrieval: RetrievalPort,
        *,
        threshold: float | None = None,
        top_k: int = 5,
    ) -> None:
        self._retrieval = retrieval
        self._threshold = threshold
        self._top_k = max(1, top_k)

    def __call__(self, turn: Any, state: Any) -> FaqAnswer:
        return self.resolve(turn, state)

    def resolve(self, turn: Any, state: Any = None) -> FaqAnswer:
        """取答案。

        形参与 FaqAnswers.resolve 保持一致（turn, state），双通道才能直接组合：
        这里原来只收 query，faq_then_kb 以 (turn, state) 调用时，
        FAQ 未命中这一支会直接 TypeError，kb 通道根本走不通。
        同时兼容直接传字符串。
        """
        message = getattr(turn, "message", turn)
        text = (str(message) if message is not None else "").strip()
        matches = self.candidates(text)
        return matches[0] if matches else FaqAnswer(_FALLBACK)

    def candidates(self, text: str) -> list[FaqAnswer]:
        """一次读取本轮的候选和出处。保留不同片段，供混合检索重排。"""
        if not text.strip():
            return []
        hits = self._retrieval.search(
            text, top_k=self._top_k, collection=_COLLECTION, threshold=self._threshold
        )
        answers = []
        for hit in hits:
            if not isinstance(hit, dict):
                continue
            excerpt = answer_body(str(hit.get("text") or ""))
            if not excerpt:
                continue
            try:
                score = float(hit.get("score") or 0.0)
            except (TypeError, ValueError):
                continue
            if not isfinite(score) or score <= 0 or score < (self._threshold or 0):
                continue
            metadata = hit.get("metadata")
            metadata = metadata if isinstance(metadata, dict) else {}
            title = str(metadata.get("title") or metadata.get("headingPath") or "").strip()
            answers.append(FaqAnswer(excerpt, title or None, source_type="kb", source_ref={
                "documentId": str(metadata.get("documentId") or ""),
                "headingPath": str(metadata.get("headingPath") or ""),
                "score": score,
            }))
        return sorted(answers, key=lambda x: x.source_ref["score"], reverse=True)[:self._top_k]
