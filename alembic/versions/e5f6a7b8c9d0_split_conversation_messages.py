"""split conversation_messages into sales_messages / teaching_messages (D-17)

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-10 21:10:00.000000

契约变更（02 文档 V1.2，17 条裁决）：

- **D-17** 营销与助教**分表存储**：`conversation_messages` 一张混装表拆成
  `sales_messages`（组员2 独占写入）与 `teaching_messages`（组员3 独占写入）。
  表名即归属，**取消 `source` 列**与 `conversationSource` 枚举。
- 表数量 12 -> 13；两表字段结构一致：id / conversation_id / user_id / role /
  message / sources / created_at。

历史数据处理：按 `source` 列把存量消息分别搬进新表，再删除旧表；`source`
为 NULL 或取不到预期值的行不搬迁（旧表该列非空，实际不存在脏数据）。
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def _create_message_table(table_name: str, user_comment: str) -> None:
    """建一张会话消息表（两表结构完全一致，只有归属不同）。"""
    op.create_table(
        table_name,
        sa.Column("id", sa.String(36), primary_key=True, comment="msg_xxx"),
        sa.Column(
            "conversation_id",
            sa.String(36),
            nullable=False,
            comment="会话归组（前端生成，conv_ 前缀）",
        ),
        sa.Column("user_id", sa.String(36), nullable=True, comment=user_comment),
        sa.Column("role", sa.String(16), nullable=False, comment="conversationRole 枚举"),
        sa.Column("message", mysql.LONGTEXT(), nullable=False, comment="消息正文"),
        sa.Column("sources", sa.JSON(), nullable=True, comment="assistant 消息的溯源数组"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index(f"ix_{table_name}_conversation_id", table_name, ["conversation_id"])
    op.create_index(f"ix_{table_name}_user_id", table_name, ["user_id"])


def upgrade() -> None:
    # 1) 建两张新表
    _create_message_table("sales_messages", "用户（游客咨询为空）")
    _create_message_table("teaching_messages", "学生（助教场景恒为 studentId）")

    # 2) 搬运存量数据：按 source 落到各自的表
    op.execute(
        "INSERT INTO sales_messages "
        "(id, conversation_id, user_id, role, message, sources, created_at) "
        "SELECT id, conversation_id, user_id, role, message, sources, created_at "
        "FROM conversation_messages WHERE source = 'sales'"
    )
    op.execute(
        "INSERT INTO teaching_messages "
        "(id, conversation_id, user_id, role, message, sources, created_at) "
        "SELECT id, conversation_id, user_id, role, message, sources, created_at "
        "FROM conversation_messages WHERE source = 'teaching'"
    )

    # 3) 删除混装旧表
    op.drop_table("conversation_messages")


def downgrade() -> None:
    """回滚到 V1.1 的单表形态（conversation_messages + source 列）。"""
    op.create_table(
        "conversation_messages",
        sa.Column("id", sa.String(36), primary_key=True, comment="msg_xxx"),
        sa.Column(
            "conversation_id",
            sa.String(36),
            nullable=False,
            comment="会话归组（前端生成）",
        ),
        sa.Column("user_id", sa.String(36), nullable=True, comment="游客为空；助教存 studentId"),
        sa.Column("role", sa.String(16), nullable=False, comment="conversationRole 枚举"),
        sa.Column("message", mysql.LONGTEXT(), nullable=False, comment="消息正文"),
        sa.Column(
            "source",
            sa.String(16),
            nullable=False,
            comment="conversationSource 枚举 sales/teaching",
        ),
        sa.Column("sources", sa.JSON(), nullable=True, comment="assistant 消息的溯源数组"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_conversation_messages_conversation_id", "conversation_messages", ["conversation_id"])
    op.create_index("ix_conversation_messages_source", "conversation_messages", ["source"])
    op.create_index("ix_conversation_messages_user_id", "conversation_messages", ["user_id"])

    op.execute(
        "INSERT INTO conversation_messages "
        "(id, conversation_id, user_id, role, message, source, sources, created_at) "
        "SELECT id, conversation_id, user_id, role, message, 'sales', sources, created_at "
        "FROM sales_messages"
    )
    op.execute(
        "INSERT INTO conversation_messages "
        "(id, conversation_id, user_id, role, message, source, sources, created_at) "
        "SELECT id, conversation_id, user_id, role, message, 'teaching', sources, created_at "
        "FROM teaching_messages"
    )

    op.drop_table("teaching_messages")
    op.drop_table("sales_messages")
