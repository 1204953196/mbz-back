"""Alembic 环境配置。

数据库 URL 由 shared.infrastructure.config 读取（单一来源，不在 alembic.ini 里写死）。
"""

from __future__ import annotations

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

import shared.infrastructure.db.models  # noqa: F401  —— 注册全部 13 张表到 metadata
from alembic import context
from contexts.self_practice.infrastructure.task_schema import metadata as practice_task_metadata
from shared.infrastructure.config import get_settings
from shared.infrastructure.db.base import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

settings = get_settings()
# ConfigParser 把 % 当成插值语法：库密码含 % 时必须转义，否则迁移直接报错
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

target_metadata = [Base.metadata, practice_task_metadata]


def run_migrations_offline() -> None:
    """离线模式：只输出 SQL。"""
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """在线模式：连库执行迁移。"""
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
