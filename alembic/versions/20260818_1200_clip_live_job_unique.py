"""Odna zhivaya zadacha klipa na chernovik: chastichnyy unikal'nyy indeks.

Prod 13.08.2026: klip zapustilsya DVAZHDY i szheg ves' balans (~1000 kr.).
V logakh kazhdaya stroka produblirovana, tri foto zagruzheny dvazhdy s
raznymi URL; den'gi konchilis' na 6-y stsene iz 7 (402 Credits insufficient).
Zaplatili za dva klipa — ne poluchili ni odnogo.

Prichina — proverka-do-vstavki v `backend/api/clip.py`: mezhdu `select`
zhivoy zadachi i sozdaniem job kod pishet tri foto na disk, eto okno v sotni
millisekund. Dva zaprosa v etot promezhutok oba vidyat pustotu i oba sozdayut
zadachu. Kodom eto ne lechitsya — gonku zakryvaet tol'ko BD.

Indeks CHASTICHNYY (tol'ko running/done): failed-zadachi ne dolzhny meshat'
povtornomu zapusku posle padeniya.

Revision ID: 20260818_1200
Revises: 20260804_1400
Create Date: 2026-08-18 12:00:00 UTC
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260818_1200"
down_revision: Union[str, None] = "20260804_1400"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Stavit chastichnyy unikal'nyy indeks, predvaritel'no snyav dubli.

    Dubli na prode uzhe est' — imenno oni i est' incident 13.08 (dve zhivye
    zadachi odnogo chernovika). Bez uborki CREATE UNIQUE INDEX upadet i
    vykat oborvetsya, poetomu lishnie zhivye zadachi gasyatsya v failed:
    ostaetsya SAMAYA RANNYAYA (ta, chto real'no schitalas' pervoy), kopii
    pomechayutsya prichinoy — istoriya zadachi ne teryaetsya.
    """
    op.execute("""
        UPDATE clip_jobs SET status = 'failed', stage = 'failed',
               error_msg = 'dubl zapuska (gonka 13.08), zakryt migratsiey'
        WHERE status IN ('running', 'done')
          AND draft_id IS NOT NULL
          AND id NOT IN (
              SELECT DISTINCT ON (draft_id) id FROM clip_jobs
              WHERE status IN ('running', 'done') AND draft_id IS NOT NULL
              ORDER BY draft_id, started_at
          )
    """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_clip_jobs_live_draft
        ON clip_jobs (draft_id)
        WHERE status IN ('running', 'done')
    """)


def downgrade() -> None:
    """Snimaet indeks. Pogashennye dubli ne voskreshayutsya — oni brak."""
    op.execute("DROP INDEX IF EXISTS uq_clip_jobs_live_draft")
