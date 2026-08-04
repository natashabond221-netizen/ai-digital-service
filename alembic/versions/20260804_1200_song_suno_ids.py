"""song_drafts: идентификаторы задачи и трека Suno

Revision ID: 20260804_1200
Revises: 20260730_1200
"""
import sqlalchemy as sa
from alembic import op

revision = "20260804_1200"
down_revision = "20260730_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Добавляет suno_task_id и suno_audio_id в song_drafts.

    Без обоих идентификаторов нельзя запросить пословные таймкоды песни
    (`get-timestamped-lyrics` требует taskId И audioId), а без них субтитры
    клипа раскладываются равномерно с нуля и разъезжаются с вокалом.

    Оба поля nullable: у существующих песен значений нет и взять их
    неоткуда — taskId нигде не сохранялся. Такие песни идут по фолбэку.
    """
    op.add_column("song_drafts",
                  sa.Column("suno_task_id", sa.String(64), nullable=True))
    op.add_column("song_drafts",
                  sa.Column("suno_audio_id", sa.String(64), nullable=True))


def downgrade() -> None:
    """Убирает оба идентификатора."""
    op.drop_column("song_drafts", "suno_audio_id")
    op.drop_column("song_drafts", "suno_task_id")
