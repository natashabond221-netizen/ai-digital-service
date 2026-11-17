"""assistant_settings — настройки ассистента (ответы голосом)

Revision ID: 20261117_1000
Revises: 20261116_1400

Ассистент, этап 4: «отвечай голосом / текстом» — команда боту, значение хранится в БД.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261117_1000"
down_revision = "20261116_1400"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблица настроек ассистента."""
    op.create_table(
        "assistant_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    """Убирает таблицу настроек."""
    op.drop_table("assistant_settings")
