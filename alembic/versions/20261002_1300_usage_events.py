"""Суточные потолки LLM-ручек и старых вебхуков: таблица usage_events.

Аудит 02.10.2026: текст песни, портрет, голос, помощник конкурсов и
вебхуки cold-lead/audit-site звали LLM/DaData без счёта. Счёт по БД —
воркеров четыре, словарь в памяти у каждого свой.

Revision ID: 20261002_1300
Revises: 20261002_1200
Create Date: 2026-10-02 13:00:00 UTC
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261002_1300"
down_revision: Union[str, None] = "20261002_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Создаёт таблицу вызовов и индексы под подсчёт за сутки."""
    op.create_table(
        "usage_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("subscriber_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("subscribers.id", ondelete="CASCADE"),
                  nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_usage_events_kind_created", "usage_events",
                    ["kind", "created_at"])
    op.create_index("ix_usage_events_sub_created", "usage_events",
                    ["subscriber_id", "created_at"])


def downgrade() -> None:
    """Удаляет таблицу вызовов."""
    op.drop_index("ix_usage_events_sub_created", table_name="usage_events")
    op.drop_index("ix_usage_events_kind_created", table_name="usage_events")
    op.drop_table("usage_events")
