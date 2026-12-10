"""JSON 工具：安全解析/序列化。

LLM 输出解析统一走这里（见 shared.infrastructure.llm.port.request_json）。
"""

from __future__ import annotations

import json
from typing import Any


def try_parse_json(text: str | None) -> Any | None:
    """尝试把文本解析为 JSON，失败返回 None（不抛异常）。

    兼容模型偶尔带 markdown 代码块包裹的情况。
    """
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None
    candidates = [raw]
    if raw.startswith("```"):
        stripped = raw.strip("`")
        if stripped.lower().startswith("json"):
            stripped = stripped[4:].strip()
        candidates.append(stripped)
    for candidate in candidates:
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            continue
    return None


def safe_dumps(value: Any, *, ensure_ascii: bool = False) -> str:
    """序列化 JSON，失败时返回空串。"""
    try:
        return json.dumps(value, ensure_ascii=ensure_ascii, default=str)
    except (TypeError, ValueError):
        return ""


def safe_loads(text: str | None, default: Any = None) -> Any:
    """反序列化 JSON，失败返回默认值。"""
    if text is None:
        return default
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return default
