"""在本地根据课程和游客已确认的信息生成营销模型的结构化结果。"""

import json
import re

from contexts.sales_assistant.domain.contacts import contact_values
from shared.infrastructure.llm.fake import FakeLLMAdapter
from shared.infrastructure.llm.port import LLMResult


class OfflineSalesModel(FakeLLMAdapter):
    """离线模式仅使用已查询的课程、经核验的 FAQ 和用户本轮填写的联系信息。"""

    def chat(
        self, messages: list[dict], *, temperature: float = 0.7,
        max_tokens: int | None = None, response_format: str | None = None,
    ) -> LLMResult:
        task, text = (item["content"] for item in messages)
        result = {}
        if task.startswith("从本轮真实课程"):
            result["reply"] = "".join(json.loads(text)[:2])
        elif task.startswith("只抽取本轮用户"):
            phones, wechats = contact_values(text)
            direction = re.search(r"想学([^，。；]+)", text)
            result = {
                "phone": next(iter(phones), None), "wechat": next(iter(wechats), None),
                "intentSubject": direction[1] if direction else None, "intentPosition": None, "remark": None,
            }
        return LLMResult(content=json.dumps(result, ensure_ascii=False), model="local-sales")
