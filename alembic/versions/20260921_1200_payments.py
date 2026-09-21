"""payments: платежи Продамуса

Revision ID: 20260921_1200
Revises: 20260918_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260921_1200"
down_revision = "20260918_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Заводит таблицу платежей.

    Строка появляется в момент уведомления, а не заранее: форму оплаты
    создаёт Продамус на своей стороне, и номер заказа мы узнаём вместе с
    уведомлением. Тем самым отличается от схемы Робокассы (ветка
    `feat/robokassa-payments`), где счёт выставлялся нами заранее.

    Уникальность `order_id` — не для порядка, а как защита: это
    единственное, что не даёт начислить один платёж дважды, когда
    уведомление повторяют. Политику повторов Продамус не раскрывает,
    поэтому полагаемся на базу, а не на их поведение.

    `amount` строкой: подпись считается от строки, «3490» и «3490.00»
    дают разные подписи. Деньги во float приносят свои 0.1 + 0.2.

    ⚠ `raw_result` хранит уведомление целиком, включая почту и телефон
    покупателя, — это персональные данные.
    """
    op.create_table(
        "payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("order_id", sa.String(128), nullable=False),
        sa.Column("amount", sa.String(32), nullable=False),
        sa.Column("email", sa.String(255), nullable=False, server_default=""),
        sa.Column("tariff", sa.String(32), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False,
                  server_default="pending"),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("raw_result", postgresql.JSONB(), nullable=False,
                  server_default=sa.text("'{}'::jsonb")),
    )
    op.create_index("uq_payments_order_id", "payments", ["order_id"],
                    unique=True)


def downgrade() -> None:
    """Снимает таблицу платежей.

    ⚠ Откат уничтожает историю платежей — восстановить её можно только из
    бэкапа или личного кабинета Продамуса. Перед откатом на проде
    выгрузить таблицу.
    """
    op.drop_index("uq_payments_order_id", table_name="payments")
    op.drop_table("payments")
