"""Вернуть статус sent разборам, у которых письмо отправлено, а статус откатился

Revision ID: 20261106_1200
Revises: 20261105_1200

05.11 повторное «Берём в работу» откатило «Золотого мебельщика» из sent в chosen:
он выпал из отметок «не доставлено» и из дневного лимита. Код починен, данные — здесь.
"""
from alembic import op

revision = "20261106_1200"
down_revision = "20261105_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """chosen/drafted с отправленным письмом → sent."""
    op.execute("UPDATE prospects SET status = 'sent' "
               "WHERE status IN ('chosen', 'drafted') AND letters ? 'sent'")


def downgrade() -> None:
    """Откатывать нечего: прежний статус был ошибкой."""
