"""sprint 3 outreach baseline: pending_review stage + last_outreach_at

Revision ID: 20260508_1000
Revises: 20260507_1000
Create Date: 2026-05-08 10:00:00 UTC

Sprint 3 фаза A — инфраструктура для реального outreach и Replies-агента:

1) Новая стадия `pending_review` в enum `lead_stage`. Сюда падают ответы,
   которые LLM-классификатор оценил с confidence < 0.8, либо случаи, когда
   агент-критик отклонил автоматический UNSUBSCRIBED. Человек подтверждает
   стадию руками во вкладке «Требует внимания» в Streamlit.

2) Колонка `last_outreach_at` (timestamp, nullable, indexed). Заполняется
   Outreach-узлом при успешной отправке. Используется:
   - для сортировки в Inbox («давно не трогали»),
   - для heartbeat-монитора (если по каналу N часов нет успешных отправок,
     а PITCHED-очередь растёт — алерт).

ALTER TYPE ... ADD VALUE — нельзя в одной транзакции с DDL/DML, поэтому
весь файл выполняется autocommit-блоком (см. comment ниже).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260508_1000"
down_revision: Union[str, None] = "20260507_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Postgres < 12 не позволяет ALTER TYPE ... ADD VALUE внутри транзакции.
    # На 12+ ограничение мягче, но для совместимости делаем autocommit-блок.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'pending_review'")

    op.add_column(
        "leads",
        sa.Column("last_outreach_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_leads_last_outreach_at",
        "leads",
        ["last_outreach_at"],
    )


def downgrade() -> None:
    # Откат:
    # - колонку last_outreach_at дропаем;
    # - значение enum 'pending_review' штатно удалить нельзя (Postgres не
    #   поддерживает ALTER TYPE ... DROP VALUE). Если очень нужно — пересоздать
    #   тип целиком, что разрушит данные. Для downgrade ограничиваемся колонкой.
    op.drop_index("ix_leads_last_outreach_at", table_name="leads")
    op.drop_column("leads", "last_outreach_at")
