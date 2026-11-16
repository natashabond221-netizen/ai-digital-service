"""exchange_orders — заказы бирж (перенос ~/fl-watch в бэкенд)

Revision ID: 20261116_1400
Revises: 20261116_1300

Ассистент, этап 3: слежка за FL.ru и Kwork на сервере сайта, оценка Haiku, отклик по кнопке.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261116_1400"
down_revision = "20261116_1300"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Таблица заказов бирж."""
    op.create_table(
        "exchange_orders",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("platform", sa.String(16), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("link", sa.String(500), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("category", sa.String(200)),
        sa.Column("label", sa.String(32)),
        sa.Column("budget", sa.String(80)),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("notified", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("verdict", sa.String(8)),
        sa.Column("verdict_reason", sa.Text()),
        sa.Column("draft", sa.Text()),
        sa.Column("hints", sa.Text()),
        sa.Column("draft_at", sa.DateTime(timezone=True)),
    )


def downgrade() -> None:
    """Убирает таблицу (заказы бирж — публичные данные, черновики откликов теряются)."""
    op.drop_table("exchange_orders")
