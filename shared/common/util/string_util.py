"""字符串工具：空值判断、截断、脱敏、空白归一。

零业务语义，供全项目共享。
"""

from __future__ import annotations

import re

_WHITESPACE_RE = re.compile(r"\s+")
_PHONE_RE = re.compile(r"(\d{3})\d*(\d{4})")


def is_blank(value: object | None) -> bool:
    """判断是否为空值：None、空串、纯空白。"""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    return False


def not_blank(value: object | None) -> bool:
    """is_blank 的反向判断。"""
    return not is_blank(value)


def normalize_whitespace(text: str | None) -> str:
    """把连续空白折叠成单个空格，并去除首尾空白。"""
    if is_blank(text):
        return ""
    return _WHITESPACE_RE.sub(" ", str(text)).strip()


def truncate(text: str | None, max_length: int, suffix: str = "...") -> str:
    """按字符数截断文本，超长时追加后缀。"""
    if text is None:
        return ""
    raw = str(text)
    if max_length <= 0:
        return ""
    if len(raw) <= max_length:
        return raw
    if len(suffix) >= max_length:
        return raw[:max_length]
    return raw[: max_length - len(suffix)] + suffix


def mask_phone(phone: str | None) -> str:
    """手机号脱敏：13812345678 -> 138****5678。"""
    if is_blank(phone):
        return ""
    raw = str(phone).strip()
    matched = _PHONE_RE.fullmatch(raw)
    if matched:
        return f"{matched.group(1)}****{matched.group(2)}"
    if len(raw) <= 4:
        return "*" * len(raw)
    return f"{raw[:3]}****{raw[-2:]}"


def mask_wechat(wechat: str | None) -> str:
    """微信号脱敏：保留首尾，中间用 *** 隐藏（如 wxid_abc01 -> wx***01）。"""
    if is_blank(wechat):
        return ""
    raw = str(wechat).strip()
    if len(raw) <= 2:
        return "*" * len(raw)
    if len(raw) <= 4:
        return raw[0] + "*" * (len(raw) - 1)
    return f"{raw[:2]}***{raw[-2:]}"


def contains_any(text: str | None, keywords: list[str]) -> bool:
    """判断文本是否包含任一关键词（大小写不敏感）。"""
    if is_blank(text) or not keywords:
        return False
    lowered = str(text).lower()
    return any(str(kw).lower() in lowered for kw in keywords)
