"""Preserve subsecond timestamps when conversations contain multiple turns."""

from sqlalchemy.dialects.mysql import DATETIME

from alembic import op

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("sales_messages", "created_at", existing_type=DATETIME(),
                    type_=DATETIME(fsp=6), existing_nullable=False, existing_comment="创建时间")


def downgrade() -> None:
    op.alter_column("sales_messages", "created_at", existing_type=DATETIME(fsp=6),
                    type_=DATETIME(), existing_nullable=False, existing_comment="创建时间")
