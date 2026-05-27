"""Sprint 14 - stadiya low_contact_quality v lead_stage enum.

Karantin dlya lidov s musornym email (info@/contact@). ALTER TYPE ADD VALUE
ne rabotaet v tranzaktsii - vypolnyaem v autocommit-bloke.

Revision ID: 20260528_1000
Revises: 20260526_1000
Create Date: 2026-05-28 10:00:00 UTC
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260528_1000"
down_revision: Union[str, None] = "20260526_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'low_contact_quality'")


def downgrade() -> None:
    # Postgres ne umeet ALTER TYPE DROP VALUE bez peresozdaniya tipa - no-op.
    pass
