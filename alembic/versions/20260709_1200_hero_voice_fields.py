"""content_heroes: gender/age/voice_id для каста голосов

Revision ID: 20260709_1200
Revises: 20260708_1200
Create Date: 2026-07-09

"""
from alembic import op
import sqlalchemy as sa

revision = "20260709_1200"
down_revision = "20260708_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("content_heroes",
                  sa.Column("gender", sa.String(16), nullable=False, server_default=""))
    op.add_column("content_heroes",
                  sa.Column("age", sa.String(16), nullable=False, server_default="adult"))
    op.add_column("content_heroes",
                  sa.Column("voice_id", sa.String(64), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("content_heroes", "voice_id")
    op.drop_column("content_heroes", "age")
    op.drop_column("content_heroes", "gender")
