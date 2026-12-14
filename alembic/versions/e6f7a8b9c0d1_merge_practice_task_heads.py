"""合并练习任务表的两个重复 head。

历史上 a7b8c9d0e1f3 与 c4d5e6f7a8b9 都创建 practice_tasks / checkpoints，
导致 upgrade head 报 Multiple head revisions。两个迁移现已幂等，这里把它们
合并成单一 head。
"""

revision = "e6f7a8b9c0d1"
down_revision = ("a7b8c9d0e1f3", "c4d5e6f7a8b9")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
