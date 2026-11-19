"""tg_topics — темы группы-форума бота Михаила

Revision ID: 20261119_1700
Revises: 20261119_1500

Спека docs/superpowers/specs/2026-11-19-bot-topics-design.md.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261119_1700"
down_revision = "20261119_1500"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблица тем: (чат, ключ) → message_thread_id."""
    op.create_table(
        "tg_topics",
        sa.Column("chat_id", sa.String(32), primary_key=True),
        sa.Column("key", sa.String(16), primary_key=True),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
    )


def downgrade() -> None:
    """Убирает таблицу тем."""
    op.drop_table("tg_topics")
