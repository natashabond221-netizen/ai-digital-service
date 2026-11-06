"""Ложные «клики» превью мессенджеров → kind=preview

Revision ID: 20261106_1300
Revises: 20261106_1200

06.11 превью WhatsApp/Telegram/ВК записались как «перешёл»: клик раньше отметки «отправил» или
в первые 3 минуты после неё. Код починен, данные — здесь.
"""
from alembic import op

revision = "20261106_1300"
down_revision = "20261106_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """clicked без отправки за 3+ минуты до него → preview."""
    op.execute("""
        UPDATE prospect_events e SET kind = 'preview'
        WHERE e.kind = 'clicked' AND NOT EXISTS (
            SELECT 1 FROM prospect_events s
            WHERE s.prospect_id = e.prospect_id AND s.kind = 'sent'
              AND e.at >= s.at + interval '3 minutes')
    """)


def downgrade() -> None:
    """Обратно не размечаем: это были превью."""
