"""sprint 5 briefer: briefed + under_qualified stages

Revision ID: 20260512_1700
Revises: 20260508_1000
Create Date: 2026-05-12 17:00:00 UTC

Sprint 5 — Briefer-узел и Tilda-аудит. Две новые стадии в `lead_stage`:

- `briefed` — клиент прошёл расширенный Tilda-аудит и набрал score ≥ порога.
  Горячий лид, Briefer-агент рекомендует пакет, идёт авто-письмо с
  подтверждением встречи.
- `under_qualified` — клиент заполнил аудит, но score ниже порога. НЕ оставляем
  в MEETING_REQUESTED (иначе зависнет), но и не теряем — идёт авто-письмо с
  чек-листом самопроверки на 6 месяцев.

ALTER TYPE ... ADD VALUE не работает в транзакции — выполняем в
autocommit-блоке (как и в миграции pending_review).
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20260512_1700"
down_revision: Union[str, None] = "20260508_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'briefed'")
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'under_qualified'")


def downgrade() -> None:
    # Postgres не умеет ALTER TYPE ... DROP VALUE без пересоздания типа.
    # Откат ограничиваем no-op: лиды в новых стадиях останутся,
    # но enum-значения сохранятся в БД (приложение их просто не будет ставить).
    pass
