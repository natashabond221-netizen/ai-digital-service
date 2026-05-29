"""Sprint 15: stadiya reality_check_failed v lead_stage enum.

Karantin dlya lidov gde sayt ne sootvetstvuet niche-presetu kampanii.
ALTER TYPE ADD VALUE trebuyet autocommit_block (vne tranzaktsii).

Revision ID: 20260529_1000
Revises: 20260528_1000
Create Date: 2026-05-29 10:00:00 UTC
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260529_1000"
down_revision: Union[str, None] = "20260528_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'reality_check_failed'")


def downgrade() -> None:
    raise NotImplementedError(
        "downgrade trebuet peresozdaniya enum, sm. dokumentatsiyu Postgres"
    )
