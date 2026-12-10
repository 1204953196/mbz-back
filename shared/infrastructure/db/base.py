"""ORM 基类与公共时间函数。

- Base：所有 13 张表的声明式基类
- utcnow()：写入 DateTime 列的 UTC naive 时间
- china_today_start_utc()：中国时区自然日起点（每日限额口径）
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import DeclarativeBase

from shared.common.util.date_util import china_today_start_utc, utcnow


class Base(DeclarativeBase):
    """全部 ORM 模型的声明式基类。"""


__all__ = ["Base", "utcnow", "china_today_start_utc", "datetime"]
