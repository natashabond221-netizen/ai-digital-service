"""ig_dm_threads: КП по ТЗ после созвона (kp_token, kp, kp_notes, kp_at)

Revision ID: 20261119_1500
Revises: 20261119_1200

Спека docs/superpowers/specs/2026-11-19-instagram-kp-design.md.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261119_1500"
down_revision = "20261119_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Поля КП в переписке директа."""
    op.add_column("ig_dm_threads", sa.Column("kp_token", sa.String(32)))
    op.add_column("ig_dm_threads", sa.Column("kp", postgresql.JSONB()))
    op.add_column("ig_dm_threads", sa.Column("kp_notes", sa.Text()))
    op.add_column("ig_dm_threads", sa.Column("kp_at", sa.DateTime(timezone=True)))
    op.create_unique_constraint("uq_ig_dm_threads_kp_token", "ig_dm_threads", ["kp_token"])


def downgrade() -> None:
    """Убирает поля КП."""
    op.drop_constraint("uq_ig_dm_threads_kp_token", "ig_dm_threads", type_="unique")
    for col in ("kp_at", "kp_notes", "kp", "kp_token"):
        op.drop_column("ig_dm_threads", col)
