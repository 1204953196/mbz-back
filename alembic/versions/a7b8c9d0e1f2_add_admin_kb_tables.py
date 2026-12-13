"""add admin console knowledge base tables (D-18 / D-19 / 02 doc v1.3 section 4.3)

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-12-11 20:30:00.000000

契约变更（02 文档 v1.3，20 条裁决）：

- **D-18** 新增后台管理上下文 `admin_console`，仅承载两个资料库管理与 9 个运维模块。
  本迁移落它的 6 张表：`kb_documents` / `kb_chunks` / `kb_index_versions` /
  `kb_retrieval_settings` / `admin_users` / `admin_audit_logs`。
  表名一律带 `kb_` / `admin_` 前缀 —— `documents` 已被课程同步缓存占用。
- **D-19** 检索按 **集合 + active 版本** 加载：`kb_index_versions.is_active` 每库唯一
  （MySQL 没有部分唯一索引，由应用层保证），`kb_retrieval_settings` 每库一行。
- 只有 `status='published'` 且 `is_enabled=1` 的资料、且其切片 `is_enabled=1` 才进索引；
  索引范围由应用层在建库时筛选，本迁移只落结构。

口径：表级显式 InnoDB + utf8mb4 + utf8mb4_unicode_ci（与 ORM 的 MYSQL_TABLE_ARGS 一致）；
列注释随 CREATE TABLE 落库；时间列存 UTC；`kb_chunks.text` 用 LONGTEXT。
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import mysql

from alembic import op

revision: str = "a7b8c9d0e1f2"
down_revision: str | None = "f6a7b8c9d0e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: 与 ORM 的 MYSQL_TABLE_ARGS 保持一致
TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def upgrade() -> None:
    # 1) 知识库资料
    op.create_table(
        "kb_documents",
        sa.Column("id", sa.String(36), primary_key=True, comment="kbd_xxx"),
        sa.Column("kb_type", sa.String(16), nullable=False, comment="kbType 枚举 sales/teaching"),
        sa.Column("title", sa.String(255), nullable=False, comment="展示标题"),
        sa.Column("file_name", sa.String(512), nullable=False, comment="原始文件名"),
        sa.Column("file_ext", sa.String(16), nullable=False, comment="fileExt 枚举 pdf/md/txt"),
        sa.Column("file_size", sa.BigInteger(), nullable=False, comment="字节"),
        sa.Column("storage_path", sa.String(512), nullable=False, comment="落盘相对路径"),
        sa.Column("course_id", sa.String(32), nullable=True, comment="外部透传（仅 teaching，可选绑定）"),
        sa.Column("chapter_id", sa.String(32), nullable=True, comment="外部透传（仅 teaching，可选绑定）"),
        sa.Column("page_count", sa.Integer(), nullable=False, server_default="0", comment="PDF 页数"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0", comment="切片数"),
        sa.Column("status", sa.String(16), nullable=False, comment="documentStatus 枚举"),
        sa.Column("error_message", sa.Text(), nullable=True, comment="失败原因"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1"), comment="是否参与检索"),
        sa.Column("created_by", sa.String(36), nullable=True, comment="上传管理员 ID（adm_xxx）"),
        sa.Column("reviewed_by", sa.String(36), nullable=True, comment="审核管理员 ID（adm_xxx）"),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True, comment="审核时间（存 UTC）"),
        sa.Column("review_comment", sa.Text(), nullable=True, comment="审核意见"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间（存 UTC）"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="更新时间（存 UTC）"),
        **TABLE_ARGS,
    )
    op.create_index("ix_kb_documents_kb_type", "kb_documents", ["kb_type"])
    op.create_index("ix_kb_documents_status", "kb_documents", ["status"])

    # 2) 知识库切片（删资料时级联删切片）
    op.create_table(
        "kb_chunks",
        sa.Column("id", sa.String(36), primary_key=True, comment="kbc_xxx"),
        sa.Column("document_id", sa.String(36), nullable=False, comment="所属资料（kbd_xxx）"),
        sa.Column("kb_type", sa.String(16), nullable=False, comment="kbType 枚举（冗余，加速按库筛选）"),
        sa.Column("seq", sa.Integer(), nullable=False, comment="文档内顺序"),
        sa.Column("text", mysql.LONGTEXT(), nullable=False, comment="切片正文（可人工编辑）"),
        sa.Column("heading_path", sa.String(512), nullable=True, comment="标题路径"),
        sa.Column("page_no", sa.Integer(), nullable=True, comment="PDF 页码"),
        sa.Column("char_count", sa.Integer(), nullable=False, comment="字数（编辑后重算）"),
        sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.text("1"), comment="人工禁用后不进索引"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间（存 UTC）"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="更新时间（存 UTC）"),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["kb_documents.id"],
            name="fk_kb_chunks_document_id",
            ondelete="CASCADE",
        ),
        **TABLE_ARGS,
    )
    op.create_index("ix_kb_chunks_document_id", "kb_chunks", ["document_id"])
    op.create_index("ix_kb_chunks_kb_type", "kb_chunks", ["kb_type"])

    # 3) 索引版本（每库一个 active，由应用层保证唯一）
    op.create_table(
        "kb_index_versions",
        sa.Column("id", sa.String(36), primary_key=True, comment="kbi_xxx"),
        sa.Column("kb_type", sa.String(16), nullable=False, comment="kbType 枚举"),
        sa.Column("version_no", sa.Integer(), nullable=False, comment="递增"),
        sa.Column("index_dir", sa.String(512), nullable=False, comment="data/kb/{kbType}/index/{versionNo}"),
        sa.Column("model_name", sa.String(255), nullable=False, comment="建库时的 embedding 模型"),
        sa.Column("dim", sa.Integer(), nullable=False, comment="向量维度"),
        sa.Column("chunk_count", sa.Integer(), nullable=False, comment="切片数"),
        sa.Column("doc_count", sa.Integer(), nullable=False, comment="资料数"),
        sa.Column("build_seconds", sa.Numeric(10, 3), nullable=False, comment="建库耗时（秒）"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("0"), comment="当前生效（每库唯一）"),
        sa.Column("built_at", sa.DateTime(), nullable=False, comment="建库时间（存 UTC）"),
        sa.UniqueConstraint("kb_type", "version_no", name="uq_kb_index_versions_kb_type_version_no"),
        **TABLE_ARGS,
    )
    op.create_index("ix_kb_index_versions_kb_type", "kb_index_versions", ["kb_type"])

    # 4) 检索配置（每库一行，读时生效）
    op.create_table(
        "kb_retrieval_settings",
        sa.Column("id", sa.String(36), primary_key=True, comment="kbs_xxx"),
        sa.Column("kb_type", sa.String(16), nullable=False, comment="kbType 枚举（每库一行）"),
        sa.Column("threshold", sa.Numeric(4, 3), nullable=False, comment="检索阈值 0~1"),
        sa.Column("top_k", sa.Integer(), nullable=False, comment="召回条数 1~20"),
        sa.Column("updated_by", sa.String(36), nullable=False, comment="修改人（adm_xxx）"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="修改时间（存 UTC）"),
        sa.UniqueConstraint("kb_type", name="uq_kb_retrieval_settings_kb_type"),
        **TABLE_ARGS,
    )

    # 5) 后台管理员账号（口令只存哈希）
    op.create_table(
        "admin_users",
        sa.Column("id", sa.String(36), primary_key=True, comment="adm_xxx"),
        sa.Column("username", sa.String(64), nullable=False, comment="登录名"),
        sa.Column("password_hash", sa.String(255), nullable=False, comment="口令哈希（永不出接口）"),
        sa.Column("display_name", sa.String(64), nullable=False, comment="展示名"),
        sa.Column("permissions", sa.JSON(), nullable=False, comment="adminPermission 键数组"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("1"), comment="停用后不可登录"),
        sa.Column("last_login_at", sa.DateTime(), nullable=True, comment="最近登录时间（存 UTC）"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间（存 UTC）"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="更新时间（存 UTC）"),
        sa.UniqueConstraint("username", name="uq_admin_users_username"),
        **TABLE_ARGS,
    )

    # 6) 操作审计（detail 只存元信息，不含资料正文与密钥）
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.String(36), primary_key=True, comment="aud_xxx"),
        sa.Column("admin_id", sa.String(36), nullable=False, comment="操作人（adm_xxx）"),
        sa.Column("action", sa.String(64), nullable=False, comment="动作键，如 document.upload / index.activate"),
        sa.Column("target_type", sa.String(32), nullable=False, comment="document / chunk / index / setting / user"),
        sa.Column("target_id", sa.String(36), nullable=True, comment="操作对象 ID"),
        sa.Column("result", sa.String(16), nullable=False, comment="auditResult 枚举 success/failed"),
        sa.Column("detail", sa.JSON(), nullable=True, comment="元信息（不含资料正文、不含密钥）"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间（存 UTC）"),
        **TABLE_ARGS,
    )
    op.create_index("ix_admin_audit_logs_admin_id", "admin_audit_logs", ["admin_id"])
    op.create_index("ix_admin_audit_logs_action", "admin_audit_logs", ["action"])
    op.create_index("ix_admin_audit_logs_created_at", "admin_audit_logs", ["created_at"])


def downgrade() -> None:
    """回滚到 v1.2（13 张表，无后台管理表）。先删有外键的子表。"""
    op.drop_table("admin_audit_logs")
    op.drop_table("admin_users")
    op.drop_table("kb_retrieval_settings")
    op.drop_table("kb_index_versions")
    op.drop_table("kb_chunks")
    op.drop_table("kb_documents")
