"""日期时间工具：统一 UTC 存储 + 中国时区自然日切分。

约定（01 文档 §5.5）：
- 接口输出一律 ISO 8601 带时区，例如 2026-12-10T12:13:35+08:00
- 数据库 DateTime 一律存 UTC naive
- 每日限额按中国时区（UTC+8）自然日切分，边界为 UTC+8 的 00:00
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

CHINA_TZ = timezone(timedelta(hours=8), name="UTC+8")
UTC = timezone.utc


def utcnow() -> datetime:
    """当前 UTC 时间（naive），用于写入数据库列。"""
    return datetime.now(UTC).replace(tzinfo=None)


def china_now() -> datetime:
    """当前中国时区时间（带时区）。"""
    return datetime.now(CHINA_TZ)


def china_today_start_utc(now: datetime | None = None) -> datetime:
    """中国时区自然日的起点，换算成 UTC naive 返回。

    例：2026-12-10 00:00:00+08:00 == 2026-12-09 16:00:00 UTC。
    """
    if now is None:
        now = china_now()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    local = now.astimezone(CHINA_TZ)
    start_local = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(UTC).replace(tzinfo=None)


def china_today_end_utc(now: datetime | None = None) -> datetime:
    """中国时区自然日的终点（不含），即次日 00:00 对应的 UTC naive。"""
    return china_today_start_utc(now) + timedelta(days=1)


def to_iso(value: datetime | None, *, assume_china: bool = False) -> str | None:
    """转 ISO 8601 字符串（带时区）。

    naive 输入默认按 UTC 解释；assume_china=True 时按中国时区解释。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=CHINA_TZ if assume_china else UTC)
    return value.astimezone(CHINA_TZ).isoformat()


def to_iso_utc(value: datetime | None) -> str | None:
    """转 UTC ISO 8601 字符串。"""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat()


def from_iso(value: str | None) -> datetime | None:
    """解析 ISO 8601 字符串为 naive UTC datetime。"""
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).replace(tzinfo=None)


def china_date_str(now: datetime | None = None) -> str:
    """中国时区自然日字符串 YYYY-MM-DD。"""
    if now is None:
        now = china_now()
    elif now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(CHINA_TZ).strftime("%Y-%m-%d")
