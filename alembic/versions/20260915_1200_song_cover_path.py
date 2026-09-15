"""song_drafts.cover_path: обложка релиза для дистрибуции

Revision ID: 20260915_1200
Revises: 20260910_1200
"""
import sqlalchemy as sa
from alembic import op

revision = "20260915_1200"
down_revision = "20260910_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет путь к готовой обложке песни.

    Обложка стоит денег (кредиты KIE), поэтому её нельзя держать только на
    диске: без записи в БД человек, закрывший вкладку, не нашёл бы уже
    оплаченный файл и заказал бы вторую.

    Nullable: у всех существующих песен обложки нет, и это законное
    состояние — кнопка «Сделать обложку» доступна на любой готовой песне.
    """
    op.add_column("song_drafts", sa.Column("cover_path", sa.Text(),
                                           nullable=True))


def downgrade() -> None:
    """Снимает cover_path. Файлы обложек на диске остаются — их чистит санация."""
    op.drop_column("song_drafts", "cover_path")
