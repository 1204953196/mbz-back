"""ORM 基类与公共类型函数。

- Base：全部 13 张表的声明式基类
- LongText：长文本列（MySQL 的 TEXT 上限 64KB，整章 Markdown 会超，统一用 LONGTEXT）
- utcnow()：写入 DateTime 列的 UTC naive 时间
- china_today_start_utc()：中国时区自然日起点（每日限额口径）
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.dialects.mysql import LONGTEXT
from sqlalchemy.orm import DeclarativeBase

from shared.common.util.date_util import china_today_start_utc, utcnow

#: 长文本列类型（02 文档 §4）。MySQL 渲染为 LONGTEXT（4GB）。
LongText = LONGTEXT

#: MySQL 表级选项：显式写死引擎与字符集，不依赖服务端默认值。
#:
#: - InnoDB：支持事务与行锁；
#: - utf8mb4 / utf8mb4_unicode_ci：完整 Unicode（含 emoji），
#:   与 docker-compose 的 --character-set-server=utf8mb4 保持一致。
MYSQL_TABLE_ARGS: dict[str, str] = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


class Base(DeclarativeBase):
    """全部 ORM 模型的声明式基类。"""


__all__ = [
    "Base",
    "LongText",
    "MYSQL_TABLE_ARGS",
    "utcnow",
    "china_today_start_utc",
    "datetime",
]
