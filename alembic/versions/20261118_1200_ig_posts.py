"""ig_posts — посты Instagram на публикацию по кнопке Михаила

Revision ID: 20261118_1200
Revises: 20261117_1000

Спека docs/superpowers/specs/2026-11-18-instagram-automation-design.md.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261118_1200"
down_revision = "20261117_1000"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблица постов Instagram."""
    op.create_table(
        "ig_posts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("caption", sa.Text(), nullable=False, server_default=""),
        sa.Column("media", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("cover_url", sa.Text()),
        sa.Column("collaborators", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("ig_media_id", sa.String(64)),
        sa.Column("permalink", sa.Text()),
        sa.Column("error", sa.Text()),
        sa.Column("steps", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("published_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_ig_posts_status", "ig_posts", ["status"])


def downgrade() -> None:
    """Убирает таблицу постов Instagram."""
    op.drop_index("ix_ig_posts_status", table_name="ig_posts")
    op.drop_table("ig_posts")
