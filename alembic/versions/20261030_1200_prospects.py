"""prospects — разборы заказчиков из 2ГИС/Яндекса для Inbox

Revision ID: 20261030_1200
Revises: 20261006_1200

Скилл /b2b-kp разбирает бизнес по открытым данным; разбор живёт отдельно
от leads, потому что в карточках 2ГИС нет ИНН. Ключ — источник + id карточки.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261030_1200"
down_revision = "20261006_1200"
branch_labels = None
depends_on = None

STATUSES = ("researched", "chosen", "drafted", "approved", "sent", "replied", "skipped")


def upgrade() -> None:
    """Создаёт таблицу prospects и тип prospect_status."""
    op.create_table(
        "prospects",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("source_id", sa.String(128), nullable=False),
        sa.Column("name", sa.String(512), nullable=False),
        sa.Column("city", sa.String(255)),
        sa.Column("website", sa.String(512)),
        sa.Column("email", sa.String(255)),
        sa.Column("phone", sa.String(64)),
        sa.Column("inn", sa.String(12)),
        sa.Column("status", sa.Enum(*STATUSES, name="prospect_status"), nullable=False,
                  server_default="researched"),
        sa.Column("summary", sa.Text()),
        sa.Column("razbor", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("razbor_md", sa.Text()),
        sa.Column("choice", postgresql.JSONB()),
        sa.Column("letters", postgresql.JSONB()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("source", "source_id", name="uq_prospects_source"),
    )
    op.create_index("ix_prospects_status", "prospects", ["status"])


def downgrade() -> None:
    """Удаляет таблицу prospects и тип prospect_status."""
    op.drop_index("ix_prospects_status", table_name="prospects")
    op.drop_table("prospects")
    sa.Enum(name="prospect_status").drop(op.get_bind(), checkfirst=True)
