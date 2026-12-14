"""新增练习任务和检查点表，保留既有业务表。

Revision ID: c4d5e6f7a8b9
Revises: b8c9d0e1f2a3
Create Date: 2026-12-12 10:20:00.000000

背景（迁移链修复）：
原文件占用 revision id `a7b8c9d0e1f2`，与 `a7b8c9d0e1f2_add_admin_kb_tables.py`
撞车 —— 两个文件同 id、同 down_revision(`f6a7b8c9d0e1`)，迁移链分叉成两个 head，
`alembic upgrade head` 直接失败（Multiple head revisions are present），
全新克隆的队友在第一步建库就卡死。

本次只改 revision id 与 down_revision，**表结构一行未动**：
- revision 改为 `c4d5e6f7a8b9`，挂在 `b8c9d0e1f2a3` 之后，
  迁移链恢复单头线性（init → charset → 契约 V1.1 → 分表 → 时间精度
  → 后台资料库 → 后台时间列 → 练习任务表）；
- 已有的库（版本戳停在 `b8c9d0e1f2a3`）执行 upgrade head 时会补建
  `practice_tasks` / `practice_task_checkpoints` 两张表，不影响既有数据。

表结构定义复用 `contexts.self_practice.infrastructure.task_schema`（组员1 的域内
Schema），保证 ORM 与迁移同源，不重复写一份列定义。
"""

from alembic import op
from contexts.self_practice.infrastructure.task_schema import checkpoints, tasks

revision = "c4d5e6f7a8b9"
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
