"""prospect_events + prospects.track_token — трекинг письма по разбору

Revision ID: 20261105_1200
Revises: 20261103_1200

Открыто ≈ (картинка 1×1), перешёл (наш редирект), ответил, не доставлено.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261105_1200"
down_revision = "20261103_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Колонка-метка письма и таблица событий."""
    op.add_column("prospects", sa.Column("track_token", sa.String(32)))
    op.create_unique_constraint("uq_prospects_track_token", "prospects", ["track_token"])
    op.create_table(
        "prospect_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("prospect_id", postgresql.UUID(as_uuid=True),
                  sa.ForeignKey("prospects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("detail", postgresql.JSONB()),
    )
    op.create_index("ix_prospect_events_prospect_id", "prospect_events", ["prospect_id"])


def downgrade() -> None:
    """Убирает таблицу событий и метку."""
    op.drop_index("ix_prospect_events_prospect_id", table_name="prospect_events")
    op.drop_table("prospect_events")
    op.drop_constraint("uq_prospects_track_token", "prospects", type_="unique")
    op.drop_column("prospects", "track_token")
