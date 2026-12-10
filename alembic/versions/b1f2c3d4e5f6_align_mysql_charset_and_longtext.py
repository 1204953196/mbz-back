"""align schema to MySQL native shape: utf8mb4 + InnoDB + LONGTEXT

Revision ID: b1f2c3d4e5f6
Revises: c37f5b050d54
Create Date: 2026-12-10 16:40:00.000000

作用：把库收敛到 ORM 声明的唯一形态，新库与老库结果一致。

- 13 张表统一为 ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci，
  不再依赖服务端默认字符集（服务端可能是 utf8mb4_0900_ai_ci，排序规则与 ORM 不一致）；
- 三个长文本列由 TEXT（上限 64KB）升级为 LONGTEXT（4GB）：
  chapters.content_md / videos.content_md / conversation_messages.message。
  SQLite 的 TEXT 无长度上限，迁到 MySQL 后整章 Markdown 会写不进去，这是切库必须补的洞。
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


revision: str = 'b1f2c3d4e5f6'
down_revision: Union[str, None] = 'c37f5b050d54'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: 全部 13 张业务表（不含 alembic_version）
TABLES = [
    'chapters',
    'conversation_messages',
    'courses',
    'documents',
    'leads',
    'practice_answers',
    'practice_questions',
    'practice_sessions',
    'student_courses',
    'student_video_progress',
    'students',
    'video_annotations',
    'videos',
]

#: (表名, 列名, 是否可空, 列注释)
LONGTEXT_COLUMNS = [
    ('chapters', 'content_md', True, '整章 Markdown'),
    ('videos', 'content_md', True, '视频讲解内容'),
    ('conversation_messages', 'message', False, '消息正文'),
]


def upgrade() -> None:
    # 1) 长文本列升级（MySQL 的 TEXT 只有 64KB，整章 Markdown 会超）
    for table, column, nullable, comment in LONGTEXT_COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=sa.Text(),
            type_=mysql.LONGTEXT(),
            existing_nullable=nullable,
            nullable=nullable,
            existing_comment=comment,
            comment=comment,
        )

    # 2) 全表统一字符集与排序规则
    for table in TABLES:
        op.execute(
            f"ALTER TABLE {table} ENGINE=InnoDB "
            f"DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
        )


def downgrade() -> None:
    for table, column, nullable, comment in LONGTEXT_COLUMNS:
        op.alter_column(
            table,
            column,
            existing_type=mysql.LONGTEXT(),
            type_=sa.Text(),
            existing_nullable=nullable,
            nullable=nullable,
            existing_comment=comment,
            comment=comment,
        )
