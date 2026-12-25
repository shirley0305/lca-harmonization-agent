"""kb_embedding: vectors of the method notes, in PostgreSQL with pgvector

Revision ID: e9b1d3f5a7c9
Revises: d7f9b1c3e5a7
Create Date: 2026-12-25 23:30:00

方法说明每一小节的向量存进数据库（原来每个进程启动后在内存里重算）。
PostgreSQL：pgvector 的 vector(384) + HNSW 索引，数据库里按余弦距离排序。SQLite：JSON 列表。
数据库没装 pgvector 扩展时不建这张表，问答照常（向量退回内存，见 app/agent/vector_store.py）；
装好扩展后 `alembic downgrade -1 && alembic upgrade head` 补建。
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import DBAPIError

revision: str = "e9b1d3f5a7c9"
down_revision: str | Sequence[str] | None = "d7f9b1c3e5a7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EMBED_DIM = 384  # 写死在迁移里（迁移不能随代码里的常量变）
log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    postgres = bind.dialect.name == "postgresql"
    if postgres:
        try:
            with bind.begin_nested():  # SAVEPOINT：失败了也不拖垮整次迁移
                bind.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        except DBAPIError:
            log.warning(
                "pgvector is not installed in this PostgreSQL: kb_embedding not created, "
                "method-note vectors stay in memory."
            )
            return
        from pgvector.sqlalchemy import Vector

        embedding = Vector(EMBED_DIM)
    else:
        embedding = sa.JSON()
    op.create_table(
        "kb_embedding",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=300), nullable=False),
        sa.Column("embedding", embedding, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_kb_embedding")),
        sa.UniqueConstraint(
            "model", "content_hash", name=op.f("uq_kb_embedding_model")
        ),
    )
    if postgres:
        # HNSW：近似最近邻索引（分层的“跳表”图），几十万条也能毫秒级找最近的；几十条时数据库会直接全扫
        op.execute(
            "CREATE INDEX ix_kb_embedding_hnsw ON kb_embedding "
            "USING hnsw (embedding vector_cosine_ops)"
        )


def downgrade() -> None:
    """Downgrade schema."""
    bind = op.get_bind()
    if sa.inspect(bind).has_table("kb_embedding"):
        op.drop_table("kb_embedding")  # 扩展留着（别的库可能也在用）
