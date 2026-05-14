"""add fio_director column to leads

Revision ID: 20260507_1000
Revises: 20260506_1300
Create Date: 2026-05-07 10:00:00 UTC

ФИО руководителя из DaData (data.management.name для юрлиц,
data.fio для ИП) в Title Case. Используется Pain-Mapper для
персонализации приветствия в pitch.

Nullable=True: у старых лидов поле дотянется при следующем
прогоне Hunter.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20260507_1000"
down_revision: Union[str, None] = "20260506_1300"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "leads",
        sa.Column("fio_director", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("leads", "fio_director")
