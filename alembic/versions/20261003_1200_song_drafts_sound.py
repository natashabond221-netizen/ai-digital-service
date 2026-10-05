"""song_drafts.sound — настройки звучания песни

Revision ID: 20261003_1200
Revises: 20261002_1400

Ручки Studio «Звучание» (темп, басы, подача, праздник, инструменты) одним
JSONB: набор будет меняться по итогам проб, а отдельные колонки требовали
бы миграции на каждую новую ручку. NULL — звучит как раньше.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "20261003_1200"
down_revision = "20261002_1400"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет необязательную колонку sound."""
    op.add_column("song_drafts", sa.Column("sound", JSONB, nullable=True))


def downgrade() -> None:
    """Убирает колонку sound."""
    op.drop_column("song_drafts", "sound")
