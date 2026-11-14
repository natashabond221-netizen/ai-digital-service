"""assistant_jobs — запуски исполнителя очереди разборов

Revision ID: 20261114_1200
Revises: 20261106_1300

Ассистент, этап 1: исполнитель на VPS сам берёт задачи (письмо по выбору, разбор очереди).
Спека: docs/superpowers/specs/2026-11-13-assistant-design.md.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261114_1200"
down_revision = "20261106_1300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблица запусков исполнителя."""
    op.create_table(
        "assistant_jobs",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("prospect_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("prospects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="running"),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("error", sa.Text()),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("usage", postgresql.JSONB()),
        sa.Column("log", sa.Text()),
    )
    op.create_index("ix_assistant_jobs_prospect_id", "assistant_jobs", ["prospect_id"])
    op.create_index("ix_assistant_jobs_status", "assistant_jobs", ["status"])


def downgrade() -> None:
    """Убирает таблицу (журнал запусков теряется — данных клиентов в нём нет)."""
    op.drop_index("ix_assistant_jobs_status", table_name="assistant_jobs")
    op.drop_index("ix_assistant_jobs_prospect_id", table_name="assistant_jobs")
    op.drop_table("assistant_jobs")
