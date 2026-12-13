"""知识库四张表（D-18 / D-19，02 文档 §4.3）。

kb_documents / kb_chunks / kb_index_versions / kb_retrieval_settings。

表名一律带 kb_ 前缀 —— documents 已被课程同步缓存占用。
D-19：检索按「集合 + active 版本」加载，每库任一时刻只有一个 active 版本
（MySQL 没有部分唯一索引，由应用层在切换版本的事务里保证唯一）。
只有 status=published 且 is_enabled=true 的资料、且其切片 is_enabled=true 才进索引。
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from shared.infrastructure.db.base import MYSQL_TABLE_ARGS, Base, LongText, utcnow


class KbDocument(Base):
    """知识库资料（上传后解析切块、审核、发布）。"""

    __tablename__ = "kb_documents"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="kbd_xxx")
    kb_type: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, comment="kbType 枚举 sales/teaching"
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False, comment="展示标题")
    file_name: Mapped[str] = mapped_column(String(512), nullable=False, comment="原始文件名")
    file_ext: Mapped[str] = mapped_column(String(16), nullable=False, comment="fileExt 枚举 pdf/md/txt")
    file_size: Mapped[int] = mapped_column(BigInteger, nullable=False, comment="字节")
    storage_path: Mapped[str] = mapped_column(String(512), nullable=False, comment="落盘相对路径")
    course_id: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="外部透传（仅 teaching，可选绑定）"
    )
    chapter_id: Mapped[str | None] = mapped_column(
        String(32), nullable=True, comment="外部透传（仅 teaching，可选绑定）"
    )
    page_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="PDF 页数"
    )
    chunk_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0", comment="切片数"
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, comment="documentStatus 枚举"
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="失败原因")
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1", comment="是否参与检索"
    )
    created_by: Mapped[str | None] = mapped_column(
        String(36), nullable=True, comment="上传管理员 ID（adm_xxx）"
    )
    reviewed_by: Mapped[str | None] = mapped_column(
        String(36), nullable=True, comment="审核管理员 ID（adm_xxx）"
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime, nullable=True, comment="审核时间（存 UTC）"
    )
    review_comment: Mapped[str | None] = mapped_column(Text, nullable=True, comment="审核意见")
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow, comment="更新时间"
    )


class KbChunk(Base):
    """知识库切片（可人工编辑；编辑后必须重新提审并重建索引）。"""

    __tablename__ = "kb_chunks"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="kbc_xxx")
    document_id: Mapped[str] = mapped_column(
        String(36), nullable=False, index=True, comment="所属资料（kbd_xxx）"
    )
    kb_type: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, comment="kbType 枚举（冗余，加速按库筛选）"
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="文档内顺序")
    text: Mapped[str] = mapped_column(LongText, nullable=False, comment="切片正文（可人工编辑）")
    heading_path: Mapped[str | None] = mapped_column(
        String(512), nullable=True, comment="标题路径"
    )
    page_no: Mapped[int | None] = mapped_column(Integer, nullable=True, comment="PDF 页码")
    char_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, comment="字数（编辑后重算）")
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="1", comment="人工禁用后不进索引"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow, comment="更新时间"
    )


class KbIndexVersion(Base):
    """知识库索引版本（每库一个 active，旧版本可回滚）。"""

    __tablename__ = "kb_index_versions"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="kbi_xxx")
    kb_type: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True, comment="kbType 枚举"
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False, comment="递增")
    index_dir: Mapped[str] = mapped_column(
        String(512), nullable=False, comment="data/kb/{kbType}/index/{versionNo}"
    )
    model_name: Mapped[str] = mapped_column(String(255), nullable=False, comment="建库时的 embedding 模型")
    dim: Mapped[int] = mapped_column(Integer, nullable=False, comment="向量维度")
    chunk_count: Mapped[int] = mapped_column(Integer, nullable=False, comment="切片数")
    doc_count: Mapped[int] = mapped_column(Integer, nullable=False, comment="资料数")
    build_seconds: Mapped[float] = mapped_column(
        Numeric(10, 3), nullable=False, comment="建库耗时（秒）"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0", comment="当前生效（每库唯一）"
    )
    built_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, comment="建库时间"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")


class KbRetrievalSetting(Base):
    """知识库检索配置（每库一行，阈值 / topK 读时生效）。"""

    __tablename__ = "kb_retrieval_settings"
    __table_args__ = MYSQL_TABLE_ARGS

    id: Mapped[str] = mapped_column(String(36), primary_key=True, comment="kbs_xxx")
    kb_type: Mapped[str] = mapped_column(String(16), nullable=False, comment="kbType 枚举（每库一行）")
    threshold: Mapped[float] = mapped_column(Numeric(4, 3), nullable=False, comment="检索阈值 0~1")
    top_k: Mapped[int] = mapped_column(Integer, nullable=False, comment="召回条数 1~20")
    updated_by: Mapped[str] = mapped_column(String(36), nullable=False, comment="修改人（adm_xxx）")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=utcnow, onupdate=utcnow, comment="更新时间"
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, comment="创建时间")


# --- 表级约束 ---
# 与迁移 a7b8c9d0e1f2 的 DDL 逐字对齐：约束用 append_constraint 挂到表上，
# 这样 __table_args__ 仍保持纯字典（表级方言参数），ORM 与迁移渲染结果一致。
KbChunk.__table__.append_constraint(
    ForeignKeyConstraint(
        ["document_id"],
        ["kb_documents.id"],
        name="fk_kb_chunks_document_id",
        ondelete="CASCADE",
    )
)
KbIndexVersion.__table__.append_constraint(
    UniqueConstraint("kb_type", "version_no", name="uq_kb_index_versions_kb_type_version_no")
)
KbRetrievalSetting.__table__.append_constraint(
    UniqueConstraint("kb_type", name="uq_kb_retrieval_settings_kb_type")
)
