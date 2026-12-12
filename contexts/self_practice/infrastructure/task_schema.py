"""练习任务的独立元数据，保持冻结业务表元数据不变。"""

from sqlalchemy import JSON, Column, DateTime, ForeignKey, Index, Integer, MetaData, String, Table

metadata = MetaData()
tasks = Table(
    "practice_tasks",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("student_id", String(64), nullable=False),
    Column("operation", String(20), nullable=False),
    Column("status", String(16), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("request_digest", String(64), nullable=False),
    Column("result", JSON),
    Column("error", JSON),
    Column("created_at", DateTime, nullable=False),
    Column("lease_until", DateTime),
    Column("lease_token", String(36)),
    Column("claims", Integer, nullable=False),
    Index("ix_practice_tasks_claim", "status", "lease_until", "created_at"),
    Index("ix_practice_tasks_owner", "student_id", "created_at"),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)
checkpoints = Table(
    "practice_task_checkpoints",
    metadata,
    Column("task_id", String(36), ForeignKey("practice_tasks.id", ondelete="CASCADE"), primary_key=True),
    Column("step_key", String(64), primary_key=True),
    Column("value", JSON, nullable=False),
    mysql_engine="InnoDB",
    mysql_charset="utf8mb4",
)
