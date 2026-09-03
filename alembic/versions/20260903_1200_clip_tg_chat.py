"""clip_jobs: чат заказчика в Telegram для адресной доставки клипа

Revision ID: 20260903_1200
Revises: 20260818_1200
"""
import sqlalchemy as sa
from alembic import op

revision = "20260903_1200"
down_revision = "20260818_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет tg_chat_id в clip_jobs.

    Прод 03.09.2026: клип собрался, а ссылка ушла в служебный чат админа —
    `deliver_clip` звал алерт-функцию, где chat_id берётся из настроек, а
    контакт заказчика игнорировался. Адресовать по @username Telegram не
    позволяет: нужен chat_id, и отдать его может только сам человек,
    написав боту первым (deep link `t.me/<бот>?start=<job_id>`).

    Поле nullable: у существующих задач чата нет и взять его неоткуда, а
    новые получают его лишь если пользователь нажал кнопку. Пустое
    значение — законное состояние, а не брак: клип в любом случае лежит в
    «Мои клипы».
    """
    op.add_column("clip_jobs",
                  sa.Column("tg_chat_id", sa.String(32), nullable=True))


def downgrade() -> None:
    """Убирает tg_chat_id."""
    op.drop_column("clip_jobs", "tg_chat_id")
