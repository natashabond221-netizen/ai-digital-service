"""contest_toasts: блок поздравлений рядом с конкурсами

Revision ID: 20260928_1400
Revises: 20260928_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20260928_1400"
down_revision = "20260928_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет блок поздравлений в таблицу программ вечера.

    Рядом с конкурсами, а не в своей таблице: это один праздник, один
    бриф и один ведущий, который открывает их вместе. Отдельная таблица
    означает вторую связь с подписчиком, второй запрос на чтение и второй
    срок уборки персональных данных — без выигрыша.

    Обе колонки nullable/с дефолтом: у существующих записей поздравлений
    нет, и это законное состояние — ведущий мог заказать только конкурсы.
    """
    op.add_column("contest_programs",
                  sa.Column("toasts", postgresql.JSONB(), nullable=True))
    op.add_column("contest_programs",
                  sa.Column("toast_errors", postgresql.JSONB(),
                            nullable=False, server_default=sa.text("'[]'::jsonb")))


def downgrade() -> None:
    """Снимает колонки поздравлений.

    ⚠ Откат уничтожает собранные блоки поздравлений. Конкурсы того же
    вечера при этом остаются — они в других колонках.
    """
    op.drop_column("contest_programs", "toast_errors")
    op.drop_column("contest_programs", "toasts")
