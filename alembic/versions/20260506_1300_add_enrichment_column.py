"""add enrichment JSONB column to leads

Revision ID: 20260506_1300
Revises: 20260506_1200
Create Date: 2026-05-06 13:00:00 UTC

Sprint 2: Researcher складывает сюда сырые digital-следы (sitemap,
виджеты, рубрики Yandex Maps, вакансии hh.ru), а Pain-Mapper — кэш
вердиктов с hash и TTL. `features` остаётся для бинарных сигналов
скоринга.

Имя колонки `enrichment` (а не `metadata`) — `metadata` зарезервировано
в SQLAlchemy под `Base.metadata`.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260506_1300"
down_revision: Union[str, None] = "20260506_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column(
            "enrichment",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("leads", "enrichment")
