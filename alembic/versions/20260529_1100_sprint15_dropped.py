"""Sprint 15: stadiya dropped v lead_stage enum.

Lidy bez kontaktnogo email otsekayutsya na etape contact_finder.
Do Sprint 15 takie lidy ne sokhranyalis' vovse (ranniy return v _process_one);
v Sprint 15 final_stage_decision vozvrashchaet LeadStage.DROPPED dlya
semanticheskoy chistoty, no zapis' v BD vse ravno propuskaetsya v
_process_one. Migratsiya nuzhna chtoby SQLAlchemy ne padal pri
nepredumotrennoy popytke zapisat' 'dropped' (defense in depth).

Revision ID: 20260529_1100
Revises: 20260529_1000
Create Date: 2026-05-29 11:00:00 UTC
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260529_1100"
down_revision: Union[str, None] = "20260529_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'dropped'")


def downgrade() -> None:
    raise NotImplementedError(
        "downgrade trebuet peresozdaniya enum, sm. dokumentatsiyu Postgres"
    )
