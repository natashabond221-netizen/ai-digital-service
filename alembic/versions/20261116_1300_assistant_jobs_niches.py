"""assistant_jobs: задачи без карточки (анализ ниш) — args, result, prospect_id необязателен

Revision ID: 20261116_1300
Revises: 20261116_1200

16.11 Михаил: бот должен сам предлагать ниши. Анализ делает исполнитель (kind=niches) —
у такой задачи нет карточки: города и фокус — в args, список ниш — в result.
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "20261116_1300"
down_revision = "20261116_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Поля задачи без карточки."""
    op.add_column("assistant_jobs", sa.Column("args", postgresql.JSONB()))
    op.add_column("assistant_jobs", sa.Column("result", postgresql.JSONB()))
    op.alter_column("assistant_jobs", "prospect_id", nullable=True)


def downgrade() -> None:
    """Задачи без карточки (анализы ниш) удаляются — иначе NOT NULL не вернуть."""
    op.execute("DELETE FROM assistant_jobs WHERE prospect_id IS NULL")
    op.alter_column("assistant_jobs", "prospect_id", nullable=False)
    op.drop_column("assistant_jobs", "result")
    op.drop_column("assistant_jobs", "args")
