"""prospect_status += queued — очередь разборов из Hunter «Найти по картам»

Revision ID: 20261103_1200
Revises: 20261030_1200
"""
from alembic import op

revision = "20261103_1200"
down_revision = "20261030_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет значение queued в тип prospect_status."""
    # ADD VALUE нельзя в транзакции на старых PG — autocommit-блок alembic.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE prospect_status ADD VALUE IF NOT EXISTS 'queued'")


def downgrade() -> None:
    """Значение из enum в PostgreSQL не удаляется — откат не нужен (строк queued не трогаем)."""
