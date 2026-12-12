"""新增练习任务和检查点表，保留既有业务表。"""

from alembic import op
from contexts.self_practice.infrastructure.task_schema import checkpoints, tasks

revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    tasks.create(bind)
    checkpoints.create(bind)


def downgrade() -> None:
    bind = op.get_bind()
    checkpoints.drop(bind)
    tasks.drop(bind)
