"""clip_photos: фото участников клипа с ролями

Revision ID: 20260730_1200
Revises: 20260720_1200
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "20260730_1200"
down_revision = "20260720_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Создаёт clip_photos и переносит в неё существующие photo_path.

    `clip_jobs.photo_path` НЕ удаляется: в проде есть выполненные задачи,
    и ломать их ради чистоты схемы незачем. Перенос идёт с ролью hero —
    до этой миграции фото в задаче было ровно одно, героя.
    """
    op.create_table(
        "clip_photos",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("job_id", UUID(as_uuid=True),
                  sa.ForeignKey("clip_jobs.id", ondelete="CASCADE"),
                  nullable=False, index=True),
        sa.Column("path", sa.String(512)),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("ord", sa.Integer, nullable=False, server_default="0"),
    )
    # gen_random_uuid() доступен в PostgreSQL 13+ без расширения (pgcrypto
    # встроен). Переносим и задачи с уже стёртым фото (path IS NULL): роль
    # участника — часть истории задачи, а не только путь к файлу.
    op.execute(
        "INSERT INTO clip_photos (id, job_id, path, role, ord) "
        "SELECT gen_random_uuid(), id, photo_path, 'hero', 0 FROM clip_jobs")


def downgrade() -> None:
    """Возвращает путь героя в clip_jobs.photo_path и убирает таблицу."""
    op.execute(
        "UPDATE clip_jobs j SET photo_path = p.path FROM clip_photos p "
        "WHERE p.job_id = j.id AND p.role = 'hero' AND p.path IS NOT NULL")
    op.drop_table("clip_photos")
