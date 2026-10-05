"""Deep link Telegram несёт токен, а не job_id: clip_jobs.tg_token_hash.

Аудит 02.10.2026: `/start <job_id>` выдавал ссылку на клип и перезаписывал
чат доставки любому, кто знал id задачи (он виден в адресах Studio).
Ссылки, выданные до выката, перестают работать — клип остаётся в «Мои
клипы».

Revision ID: 20261002_1400
Revises: 20261002_1300
Create Date: 2026-10-02 14:00:00 UTC
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261002_1400"
down_revision: Union[str, None] = "20261002_1300"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Добавляет колонку хеша токена и индекс для поиска по нему."""
    op.add_column("clip_jobs", sa.Column("tg_token_hash", sa.String(64),
                                         nullable=True))
    op.create_index("ix_clip_jobs_tg_token_hash", "clip_jobs",
                    ["tg_token_hash"])


def downgrade() -> None:
    """Снимает индекс и колонку."""
    op.drop_index("ix_clip_jobs_tg_token_hash", table_name="clip_jobs")
    op.drop_column("clip_jobs", "tg_token_hash")
