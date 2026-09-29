"""produce_jobs: статус awaiting — гейт раскадровки

Revision ID: 20260929_1200
Revises: 20260928_1400

Ветки рилсов и конкурсов отошли от одной точки (20260921_1200) и дали две
головы — `alembic upgrade head` на такой цепочке падает. Перецеплено за
конкурсы: эта миграция трогает только produce_jobs, пересечений с ними нет,
поэтому порядок между ними свободный.
"""
from alembic import op

revision = "20260929_1200"
down_revision = "20260928_1400"
branch_labels = None
depends_on = None

_OLD = "status IN ('running', 'done', 'done_partial', 'failed')"
_NEW = "status IN ('running', 'awaiting', 'done', 'done_partial', 'failed')"


def upgrade() -> None:
    """Разрешает статус `awaiting` у produce-job.

    Генерация сцен платная, поэтому Режиссёр теперь может остановиться на
    раскадровке и ждать человека. Пока статуса нет в CHECK, попытка встать
    на паузу падает с IntegrityError и job уходит в `failed`.
    """
    op.drop_constraint("ck_produce_jobs_status", "produce_jobs", type_="check")
    op.create_check_constraint("ck_produce_jobs_status", "produce_jobs", _NEW)


def downgrade() -> None:
    """Возвращает прежний список статусов.

    Зависшие в `awaiting` job'ы сначала переводятся в `failed`: иначе новый
    CHECK не создастся на непустой таблице.
    """
    op.execute("UPDATE produce_jobs SET status = 'failed' WHERE status = 'awaiting'")
    op.drop_constraint("ck_produce_jobs_status", "produce_jobs", type_="check")
    op.create_check_constraint("ck_produce_jobs_status", "produce_jobs", _OLD)
