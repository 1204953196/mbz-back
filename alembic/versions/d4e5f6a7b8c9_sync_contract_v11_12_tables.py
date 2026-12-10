"""sync schema to contract V1.1 (12 tables / D-14 / D-15 / D-16)

Revision ID: d4e5f6a7b8c9
Revises: b1f2c3d4e5f6
Create Date: 2026-12-10 18:20:00.000000

契约变更（02 文档 V1.1，16 条裁决）：

- **D-14** 两类 ID 严格区分：courseId / chapterId / videoId / studentId 是**外部透传 ID**
  （原样透传、不加前缀、不转数字；视频 id 是 19 位雪花 ID，必须字符串存取与下发）
- **D-15** 视频时长是**浮点秒**（Numeric(10,3)），不再取整
- **D-16** 上游直接给出 courseDocument，锚点截取链路整体废弃 -> 删除 video_annotations 表
- 表数量 13 -> 12；videos 按上游既有接口形状重建；chapters 增 course_id

说明：videos / chapters 是**同步缓存表**（数据由既有课程系统同步而来、可重建），
这里直接重建以保证列序与类型一次到位；同步数据由同步任务或 scripts/seed_data.py 重新写入。
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "b1f2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_ARGS = {
    "mysql_engine": "InnoDB",
    "mysql_charset": "utf8mb4",
    "mysql_collate": "utf8mb4_unicode_ci",
}


def upgrade() -> None:
    # 1) D-16：锚点截取链路废弃，删除 video_annotations
    op.drop_table("video_annotations")

    # 2) videos 按上游既有接口形状重建（D-14/D-15/D-16）
    op.drop_table("videos")
    op.create_table(
        "videos",
        sa.Column("id", sa.String(32), primary_key=True, comment="外部透传：上游 id（雪花 ID 字符串）"),
        sa.Column("course_id", sa.String(32), nullable=False, comment="所属课程（外部透传）"),
        sa.Column("chapter_id", sa.String(32), nullable=True, comment="所属章节（外部透传）"),
        sa.Column("title", sa.String(255), nullable=False, comment="视频标题"),
        sa.Column("video_source_id", sa.String(64), nullable=True, comment="上游视频源标识（透传，不使用）"),
        sa.Column("video_original_name", sa.String(512), nullable=True, comment="原始文件名（透传）"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0", comment="讲解顺序（上游 sort）"),
        sa.Column("duration_seconds", sa.Numeric(10, 3), nullable=False, server_default="0", comment="时长（浮点秒，D-15）"),
        sa.Column("course_document", mysql.LONGTEXT(), nullable=True, comment="课件内容（出题上下文 FR-012）"),
        sa.Column("summary", mysql.LONGTEXT(), nullable=True, comment="知识点摘要（章节考试上下文 FR-036）"),
        sa.Column("status", sa.String(32), nullable=True, comment="上游状态（透传，不参与业务判断）"),
        sa.Column("progress", sa.Numeric(5, 3), nullable=True, comment="上游观看进度（参考值）"),
        sa.Column("is_free", sa.Boolean(), nullable=False, server_default=sa.text("0"), comment="是否免费"),
        sa.Column("play_count", sa.Integer(), nullable=False, server_default="0", comment="播放次数（透传）"),
        sa.Column("size", sa.Integer(), nullable=True, comment="文件大小（透传）"),
        sa.Column("version", sa.Integer(), nullable=True, comment="版本号（透传）"),
        sa.Column("doc_title", sa.String(255), nullable=True, comment="关联文档标题（透传）"),
        sa.Column("doc_url", sa.String(512), nullable=True, comment="关联文档地址（透传）"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="上游创建时间（存 UTC）"),
        sa.Column("updated_at", sa.DateTime(), nullable=False, comment="上游修改时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_videos_course_id", "videos", ["course_id"])
    op.create_index("ix_videos_chapter_id", "videos", ["chapter_id"])

    # 3) chapters 重建：id 改外部透传宽度，增 course_id
    op.drop_table("chapters")
    op.create_table(
        "chapters",
        sa.Column("id", sa.String(32), primary_key=True, comment="外部透传：上游 chapterId"),
        sa.Column("course_id", sa.String(32), nullable=False, comment="所属课程（外部透传，学情按课程聚合用）"),
        sa.Column("document_id", sa.String(36), nullable=False, comment="所属文档"),
        sa.Column("title", sa.String(255), nullable=False, comment="章节标题"),
        sa.Column("content_md", mysql.LONGTEXT(), nullable=True, comment="整章 Markdown（保留标题与代码块）"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0", comment="顺序"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_chapters_course_id", "chapters", ["course_id"])
    op.create_index("ix_chapters_document_id", "chapters", ["document_id"])

    # 4) courses.id 收窄到外部透传宽度（雪花 ID 19 位，String(32) 足够）
    op.alter_column(
        "courses",
        "id",
        existing_type=sa.String(36),
        type_=sa.String(32),
        existing_nullable=False,
    )

    # 5) 消息正文统一 LONGTEXT
    op.alter_column(
        "conversation_messages",
        "message",
        existing_type=mysql.LONGTEXT(),
        type_=mysql.LONGTEXT(),
        existing_nullable=False,
    )


def downgrade() -> None:
    """回滚到 V1.0 的 13 表形态（视频字段退回 content_md / mp4_url，时长取整）。"""
    op.alter_column(
        "conversation_messages",
        "message",
        existing_type=mysql.LONGTEXT(),
        type_=sa.Text(),
        existing_nullable=False,
    )

    op.alter_column(
        "courses",
        "id",
        existing_type=sa.String(32),
        type_=sa.String(36),
        existing_nullable=False,
    )

    op.drop_table("chapters")
    op.create_table(
        "chapters",
        sa.Column("id", sa.String(36), primary_key=True, comment="cha_xxx"),
        sa.Column("document_id", sa.String(36), nullable=False, comment="所属文档"),
        sa.Column("title", sa.String(255), nullable=False, comment="章节标题"),
        sa.Column("content_md", mysql.LONGTEXT(), nullable=True, comment="整章 Markdown"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0", comment="顺序"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_chapters_document_id", "chapters", ["document_id"])

    op.drop_table("videos")
    op.create_table(
        "videos",
        sa.Column("id", sa.String(36), primary_key=True, comment="vid_xxx"),
        sa.Column("chapter_id", sa.String(36), nullable=False, comment="所属章节"),
        sa.Column("title", sa.String(255), nullable=False, comment="视频标题"),
        sa.Column("duration_seconds", sa.Integer(), nullable=False, server_default="0", comment="时长（秒）"),
        sa.Column("mp4_url", sa.String(512), nullable=True, comment="视频地址"),
        sa.Column("sort_order", sa.Integer(), nullable=False, server_default="0", comment="讲解顺序"),
        sa.Column("content_md", mysql.LONGTEXT(), nullable=True, comment="视频讲解内容"),
        sa.Column("summary", sa.Text(), nullable=True, comment="知识点摘要"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_videos_chapter_id", "videos", ["chapter_id"])

    op.create_table(
        "video_annotations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("video_id", sa.String(36), nullable=False, comment="所属视频"),
        sa.Column("start_sentence", sa.Text(), nullable=True, comment="起始句"),
        sa.Column("end_sentence", sa.Text(), nullable=True, comment="结束句"),
        sa.Column("fallback_range", sa.Text(), nullable=True, comment="兜底区间"),
        sa.Column("note", sa.Text(), nullable=True, comment="备注"),
        sa.Column("created_at", sa.DateTime(), nullable=False, comment="创建时间"),
        **TABLE_ARGS,
    )
    op.create_index("ix_video_annotations_video_id", "video_annotations", ["video_id"])
