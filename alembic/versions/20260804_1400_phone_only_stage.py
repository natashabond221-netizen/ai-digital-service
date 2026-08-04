"""Apify: stadiya phone_only v lead_stage enum.

Lidy, u kotorykh Apify nashel telefon, no ne nashel email. Do etoy spec'i
takie lidy vybrasyvalis' (`chosen_email is None` -> DROP). Zadacha 0 pokazala:
telefon est' u 100% kartochek, email — u poloviny, tak chto pravilo «net email
-> vybros» upolovinivalo effekt fitchi.

V otlichie ot `dropped` (migratsiya 20260529_1100) znacheniya `phone_only`
v prod-enum NET — proverno 2026-08-04, 21 znachenie.

Revision ID: 20260804_1400
Revises: 20260804_1200
Create Date: 2026-08-04 14:00:00 UTC

Nomer 20260804_1200 uzhe zanyat v main (`20260804_1200_song_suno_ids.py`) —
poetomu 1400. Sovetnik postavil `down_revision = "20260804_1200"` (bylo
"20260730_1200"): obe revizii shli ot odnogo roditelya i posle merge dali by
DVA heada, `alembic upgrade head` na prode upal by. Migratsii nezavisimy
(tam song_drafts, zdes' enum lead_stage), poetomu vystraivayutsya v tsepochku
bez merge-revizii. Poryadok nakata znacheniya ne imeet.
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260804_1400"
down_revision: Union[str, None] = "20260804_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'phone_only'")


def downgrade() -> None:
    """Snyatie znacheniya iz enum trebuet peresozdaniya tipa.

    Postgres ne umeet DROP VALUE. Poluchennye lidy prishlos' by perevodit'
    v druguyu stadiyu, chto teryaet dannye — sm. migratsiyu 20260529_1100,
    tam to zhe reshenie dlya `dropped`.
    """
    raise NotImplementedError(
        "downgrade trebuet peresozdaniya enum, sm. dokumentatsiyu Postgres"
    )
