"""补齐后台表的时间列（对齐 02 文档 v1.3 §4.3）。

背景：上一版后台表迁移（a7b8c9d0e1f2）漏了两列，与冻结契约不一致：

- kb_index_versions 缺 created_at（02 文档 §4 前言：所有表 created_at 非空）
- kb_retrieval_settings 缺 created_at（契约列出 created_at / updated_at）

本次只补列，不改其它结构；补完 ORM / Alembic / 契约三者一致。

注：admin_audit_logs **不补** updated_at —— 契约 §4.3 该表只列 created_at，
审计日志是只追加记录、不会被更新，因此没有 updated_at 语义。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "b8c9d0e1f2a3"
down_revision: str | None = "a7b8c9d0e1f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "kb_index_versions",
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"), comment="创建时间"),
    )
    op.add_column(
        "kb_retrieval_settings",
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP"), comment="创建时间"),
    )


def downgrade() -> None:
    op.drop_column("kb_retrieval_settings", "created_at")
    op.drop_column("kb_index_versions", "created_at")
