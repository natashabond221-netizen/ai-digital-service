"""Гонки квоты: одна живая задача песни на черновик, заявка на обложку.

Аудит 02.10.2026: два параллельных запуска песни одного черновика оба
проходили проверку «нет ли уже задачи» и оплачивали Suno дважды; два
параллельных заказа обложки оба платили KIE. Песню закрывает частичный
уникальный индекс (по образцу `uq_clip_jobs_live_draft`, 20260818_1200),
обложку — колонка заявки `song_drafts.cover_claimed_at`.

Revision ID: 20261002_1200
Revises: 20260929_1200
Create Date: 2026-10-02 12:00:00 UTC
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261002_1200"
down_revision: Union[str, None] = "20260929_1200"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Гасит дубли живых задач песни, ставит индекс и колонку заявки.

    Дубли гасятся в failed (остаётся самая ранняя), иначе CREATE UNIQUE
    INDEX упадёт на проде, где гонка уже могла случиться.
    """
    op.add_column("song_drafts", sa.Column(
        "cover_claimed_at", sa.DateTime(timezone=True), nullable=True))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
            UPDATE song_jobs SET status = 'failed', stage = 'failed',
                   error_msg = 'dubl zapuska, zakryt migratsiey 20261002_1200'
            WHERE status IN ('running', 'done')
              AND draft_id IS NOT NULL
              AND id NOT IN (
                  SELECT DISTINCT ON (draft_id) id FROM song_jobs
                  WHERE status IN ('running', 'done') AND draft_id IS NOT NULL
                  ORDER BY draft_id, started_at
              )
        """)
    op.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS uq_song_jobs_live_draft
        ON song_jobs (draft_id)
        WHERE status IN ('running', 'done')
    """)


def downgrade() -> None:
    """Снимает индекс и колонку. Погашенные дубли не воскрешаются."""
    op.execute("DROP INDEX IF EXISTS uq_song_jobs_live_draft")
    op.drop_column("song_drafts", "cover_claimed_at")
