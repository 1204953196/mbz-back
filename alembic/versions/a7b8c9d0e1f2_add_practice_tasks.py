"""新增练习任务和检查点表，保留既有业务表。"""

from alembic import op
from contexts.self_practice.infrastructure.task_schema import checkpoints, tasks

# 原 revision id 与 a7b8c9d0e1f2_add_admin_kb_tables.py 重复（同一 id 落在
# f6a7b8c9d0e1 之后会形成两个 head，alembic 直接报 Multiple heads）。
# 这里改成本文件自己的 id，并接在后台表的末尾，链条恢复成单 head。
revision = "a7b8c9d0e1f3"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # 两个重复的练习任务迁移可能同时存在于历史链中；建表必须幂等。
    tasks.create(bind, checkfirst=True)
    checkpoints.create(bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    checkpoints.drop(bind, checkfirst=True)
    tasks.drop(bind, checkfirst=True)
