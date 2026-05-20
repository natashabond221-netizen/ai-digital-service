# План реализации: Idempotent Send Pattern

> **Для агентов-исполнителей:** ОБЯЗАТЕЛЬНЫЙ СУБ-SKILL — superpowers:subagent-driven-development (рекомендовано) или superpowers:executing-plans. Шаги отмечаются чекбоксами `- [ ]`.

**Цель:** Добавить таблицу `outreach_attempts` + хелпер `safe_send_email()`, чтобы любой ad-hoc-скрипт отправки был идемпотентен по `tx_id` и не мог случайно отправить повторно (никаких больше triple-send-инцидентов как с АСОИК).

**Архитектура:** Новая таблица `outreach_attempts` в Postgres с уникальной колонкой `tx_id`, доступ к ней через единственный хелпер `backend/services/outreach_sender.safe_send_email()`. До вызова UniSender API делается pre-flight-проверка по `tx_id` — если запись уже в статусе `sent`, возвращаем её без API-вызова. Порядок «INSERT → API → UPDATE» гарантирует, что даже падение между шагами не приведёт к дублирующей отправке.

**Стек:** SQLAlchemy 2.x (sync ORM), Alembic, psycopg2, asyncio (UniSender API асинхронен). Pytest пока не подключаем — тестов в проекте нет, согласно CLAUDE.md §2 «простота прежде всего» обходимся smoke-тестами на VPS.

---

## Структура файлов

**Создаются:**
- `alembic/versions/20260520_0900_outreach_attempts.py` — миграция: новая таблица + бакфилл-INSERT для АСОИК
- `backend/services/__init__.py` — маркер пакета (почти пустой)
- `backend/services/outreach_sender.py` — хелпер `safe_send_email()`
- `scripts/send_pilot.py` — эталонный send-скрипт, использует `safe_send_email`. Шаблон для будущих batch-скриптов
- `docs/sprint9_outreach_safety.md` — краткая инструкция для контрибьюторов: как писать безопасный send-скрипт

**Изменяются:**
- `backend/db/models.py` — добавляем класс ORM-модели `OutreachAttempt` (после `Lead`, перед `SowDraft`)

---

## Задача 1: Миграция Alembic с таблицей + бакфилл АСОИК

**Файлы:**
- Создать: `alembic/versions/20260520_0900_outreach_attempts.py`

- [ ] **Шаг 1: Создать файл миграции**

```python
"""sprint 9 outreach safety: outreach_attempts table + ASOIK backfill

Revision ID: 20260520_0900
Revises: 20260513_1000
Create Date: 2026-05-20 09:00:00 UTC

Sprint 9 — Idempotent Send Pattern.

После triple-send-инцидента с prm@asoik.com (2026-05-20, 3 копии письма
ушли за 10 секунд из-за SQL-ошибки в SSH retry-loop) все ad-hoc
send-скрипты ОБЯЗАНЫ ходить через
`backend.services.outreach_sender.safe_send_email`. Хелпер опирается
на таблицу `outreach_attempts` с уникальной колонкой `tx_id` —
pre-flight-проверка до UniSender API защищает от дублей.

Миграция также сидит одну строку для АСОИК (5904370029) с реальным
job_id первого из 3 отправленных писем, чтобы любой будущий вызов
safe_send_email с tx_id='5904370029:v9.4:pilot-asoik-original'
сразу вернул status='sent' без API-вызова.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260520_0900"
down_revision: Union[str, None] = "20260513_1000"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "outreach_attempts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "lead_inn",
            sa.String(length=12),
            sa.ForeignKey("leads.inn", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
        sa.Column(
            "tx_id",
            sa.String(length=128),
            nullable=False,
            unique=True,
        ),
        sa.Column("channel", sa.String(length=32), nullable=False),
        sa.Column("template_version", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("provider_job_id", sa.String(length=64), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("recipient_email", sa.String(length=255), nullable=True),
        sa.Column("subject", sa.String(length=512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_outreach_attempts_lead_status",
        "outreach_attempts",
        ["lead_inn", "status"],
    )

    # Бакфилл: pilot АСОИК уже отправлен (3 копии из-за triple-send-
    # инцидента). Сидим ОДНУ строку с первым job_id — этого достаточно
    # чтобы заблокировать любые будущие safe_send_email с этим tx_id.
    # Остальные 2 job_id (триплет) хранятся в leads.enrichment.outreach_log
    # и leads.enrichment.incidents.
    op.execute(
        """
        INSERT INTO outreach_attempts (
            lead_inn, tx_id, channel, template_version, status,
            provider_job_id, recipient_email, subject, sent_at
        ) VALUES (
            '5904370029',
            '5904370029:v9.4:pilot-asoik-original',
            'email_unisender',
            'v9.4',
            'sent',
            '1wPc6y-000mCR-CG1b',
            'prm@asoik.com',
            'Михаил Геннадьевич, как оптимизировать учёт материалов?',
            '2026-05-20 08:17:04+00'
        )
        """
    )


def downgrade() -> None:
    op.drop_index("ix_outreach_attempts_lead_status", table_name="outreach_attempts")
    op.drop_table("outreach_attempts")
```

- [ ] **Шаг 2: Проверить синтаксис (без обращения к БД)**

Запустить: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile alembic/versions/20260520_0900_outreach_attempts.py`
Ожидаем: exit code 0, вывод пустой.

- [ ] **Шаг 3: Закоммитить миграцию**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add alembic/versions/20260520_0900_outreach_attempts.py
git commit -m "feat(db): outreach_attempts table + ASOIK pilot backfill

Миграция для idempotent send pattern (см. docs/superpowers/specs/
2026-05-20-idempotent-send-pattern-design.md).

Таблица outreach_attempts: уникальная колонка tx_id блокирует дубли.
Бакфилл: одна строка для АСОИК с первым job_id из 3 отправленных копий.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Задача 2: ORM-модель OutreachAttempt

**Файлы:**
- Изменить: `backend/db/models.py` — добавить новый класс

- [ ] **Шаг 1: Найти точку вставки**

В `backend/db/models.py` найди `class Lead(Base):` и `__tablename__ = "sow_drafts"`. Новая модель ставится МЕЖДУ ними — после полного закрытия класса `Lead`, перед классом sow_drafts.

Команда для поиска точных номеров строк:
```bash
grep -n '__tablename__\|^class ' /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/backend/db/models.py
```

- [ ] **Шаг 2: Добавить импорты в начало `backend/db/models.py`**

Найди существующий блок импортов:
```python
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ...
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
```

Добавь `UUID` к существующему импорту из `postgresql`:
```python
from sqlalchemy.dialects.postgresql import JSONB, UUID
```

И добавь `import uuid` в самом верху файла (после `from datetime import datetime`).

- [ ] **Шаг 3: Вставить класс OutreachAttempt**

Вставить ПЕРЕД строкой с `__tablename__ = "sow_drafts"` (используй Edit-tool якорь на этой строке). Содержимое класса:

```python
class OutreachAttempt(Base):
    """Одна попытка outreach-отправки. Idempotency-сторож по tx_id.

    Используется ad-hoc send-скриптами через
    `backend.services.outreach_sender.safe_send_email`. Запись со
    `status='pending'` создаётся ДО вызова UniSender API; повторный
    запуск скрипта с тем же `tx_id` сразу видит `status='sent'` и
    выходит без API-вызова.

    `tx_id` — единственный ключ идемпотентности. Рекомендуемый формат:
    `f"{lead_inn}:{template_version}:{batch_id}"`, например
    `5904370029:v9.4:pilot-asoik-original`. Но safe_send_email
    принимает любую уникальную строку.

    История отправок остаётся даже если лид удалён (FK SET NULL),
    потому что аналитика «куда мы слали» важнее ссылочной целостности.
    """
    __tablename__ = "outreach_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    lead_inn: Mapped[str | None] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tx_id: Mapped[str] = mapped_column(
        String(128), unique=True, nullable=False
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    template_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    provider_job_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    recipient_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    subject: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    sent_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        Index("ix_outreach_attempts_lead_status", "lead_inn", "status"),
    )
```

- [ ] **Шаг 4: Проверить синтаксис файла**

Запустить: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile backend/db/models.py`
Ожидаем: exit code 0, вывод пустой.

- [ ] **Шаг 5: Закоммитить**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add backend/db/models.py
git commit -m "feat(models): OutreachAttempt ORM-модель

Пара к таблице outreach_attempts из миграции
20260520_0900_outreach_attempts. Используется хелпером
backend.services.outreach_sender.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Задача 3: Пакет backend/services + хелпер safe_send_email

**Файлы:**
- Создать: `backend/services/__init__.py`
- Создать: `backend/services/outreach_sender.py`

- [ ] **Шаг 1: Создать `backend/services/__init__.py`**

Содержимое (одна строка docstring):
```python
"""Backend services — общие хелперы, которыми пользуются агенты и ad-hoc-скрипты."""
```

- [ ] **Шаг 2: Создать `backend/services/outreach_sender.py`**

```python
"""
Idempotent send helper для ad-hoc outreach-скриптов.

После triple-send-инцидента с pilot АСОИК (2026-05-20, 3 копии письма
ушли за 10 секунд из-за SQL-ошибки в SSH retry-loop) все ad-hoc
send-скрипты ОБЯЗАНЫ ходить через safe_send_email — он гарантирует,
что повторный запуск с тем же tx_id не вызовет UniSender API повторно.

Архитектура (см. docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md):
- Запись OutreachAttempt со status='pending' создаётся ДО вызова API.
- IntegrityError по unique(tx_id) → читаем существующую запись.
- Если статус 'sent'/'permanent_failure' → возвращаем без API-вызова.
- Если 'pending' старше 60 секунд → считаем предыдущую попытку
  оборванной, переводим в 'failed' и продолжаем как новая попытка.

Вне scope:
- backend.agents.briefer.runner._send_briefer_email не использует этот
  helper — Briefer вызывается из webhook-обработчика без shell-обёртки,
  retry-loop там невозможен.
- Outreach-узел графа (outreach_channel='manual' сейчас) — при
  активации будет интегрирован отдельно.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.channels.base import ChannelRecipient, SendStatus
from backend.channels.email_unisender import EmailUnisenderChannel
from backend.db.models import OutreachAttempt

# Максимальный возраст 'pending' записи, после которого считаем
# предыдущую попытку оборванной. 60s покрывает реальный HTTP-таймаут
# UniSender (15s) + запас на сетевые ретраи.
PENDING_TIMEOUT_SECONDS = 60


def safe_send_email(
    *,
    db: Session,
    lead_inn: str,
    tx_id: str,
    subject: str,
    body: str,
    recipient_email: str,
    recipient_name: str,
    fio_director: str | None,
    template_version: str,
) -> OutreachAttempt:
    """Идемпотентная отправка одного письма через UniSender Go.

    Args:
        db: открытая sync-сессия SQLAlchemy. Caller commit'ает свои
            изменения (например, обновление leads.stage), функция
            commit'ает только свои строки в outreach_attempts.
        lead_inn: ИНН лида (для FK + tx_id).
        tx_id: уникальный ключ. Рекомендуемый формат
            `f"{lead_inn}:{template_version}:{batch_id}"`.
        subject: тема письма.
        body: текст письма (plain).
        recipient_email: куда слать.
        recipient_name: имя/название компании для логов.
        fio_director: ФИО директора (для блока «Кому» в письме).
        template_version: версия Pain-Mapper/шаблона (для аналитики).

    Returns:
        OutreachAttempt — финальное состояние записи в БД. Caller
        смотрит на attempt.status (sent/failed/permanent_failure)
        и attempt.provider_job_id.

    Raises:
        Не raise'ит при бизнес-ошибках канала — все они в
        OutreachAttempt.status. Программные ошибки (БД unreachable
        и т.п.) пробрасываются как есть.
    """
    # 1. Pre-flight: пытаемся вставить pending-запись. Если tx_id уже
    #    существует — IntegrityError, читаем существующую.
    new_attempt = OutreachAttempt(
        lead_inn=lead_inn,
        tx_id=tx_id,
        channel="email_unisender",
        template_version=template_version,
        status="pending",
        recipient_email=recipient_email,
        subject=subject,
    )
    try:
        db.add(new_attempt)
        db.commit()
        db.refresh(new_attempt)
        attempt = new_attempt
        logger.info(f"safe_send_email: создана pending tx_id={tx_id}")
    except IntegrityError:
        db.rollback()
        attempt = db.scalar(
            select(OutreachAttempt).where(OutreachAttempt.tx_id == tx_id)
        )
        if attempt is None:
            # Невероятно (IntegrityError был на unique, но SELECT не нашёл
            # запись) — пробрасываем как программную ошибку.
            raise RuntimeError(
                f"safe_send_email: IntegrityError на tx_id={tx_id}, но SELECT не нашёл запись"
            )

        if attempt.status == "sent":
            logger.info(
                f"safe_send_email: tx_id={tx_id} уже отправлен "
                f"(job_id={attempt.provider_job_id}), пропускаем"
            )
            return attempt
        if attempt.status == "permanent_failure":
            logger.warning(
                f"safe_send_email: tx_id={tx_id} permanent_failure "
                f"({attempt.error}), пропускаем"
            )
            return attempt
        if attempt.status == "pending":
            age_s = (
                datetime.now(timezone.utc) - attempt.created_at
            ).total_seconds()
            if age_s < PENDING_TIMEOUT_SECONDS:
                logger.warning(
                    f"safe_send_email: tx_id={tx_id} in flight "
                    f"(age={age_s:.1f}s), пропускаем"
                )
                return attempt
            # Старше 60s — переводим в failed и продолжаем как новая попытка.
            logger.warning(
                f"safe_send_email: tx_id={tx_id} pending слишком долго "
                f"(age={age_s:.1f}s), помечаем failed и пробуем заново"
            )
            attempt.status = "failed"
            attempt.error = "previous_attempt_timeout"
            db.commit()
        # status == 'failed' — продолжаем как новая попытка, переводим в pending.
        attempt.status = "pending"
        attempt.error = None
        db.commit()
        db.refresh(attempt)

    # 2. Вызов UniSender API
    channel = EmailUnisenderChannel()
    recipient = ChannelRecipient(
        inn=lead_inn,
        name=recipient_name,
        email=recipient_email,
        fio_director=fio_director,
    )

    async def _do_send() -> Any:
        return await channel.send(recipient, subject, body)

    result = asyncio.run(_do_send())

    # 3. Фиксируем результат
    if result.status == SendStatus.SENT:
        attempt.status = "sent"
        attempt.provider_job_id = result.provider_message_id
        attempt.sent_at = datetime.now(timezone.utc)
    elif result.status == SendStatus.PERMANENT_FAILURE:
        attempt.status = "permanent_failure"
        attempt.error = result.error
    else:  # SendStatus.RETRY
        attempt.status = "failed"
        attempt.error = result.error

    db.commit()
    db.refresh(attempt)
    logger.info(
        f"safe_send_email: tx_id={tx_id} → status={attempt.status} "
        f"job_id={attempt.provider_job_id} error={attempt.error}"
    )
    return attempt
```

- [ ] **Шаг 3: Проверить синтаксис обоих файлов**

Запустить: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile backend/services/__init__.py backend/services/outreach_sender.py`
Ожидаем: exit code 0, вывод пустой.

- [ ] **Шаг 4: Закоммитить**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add backend/services/__init__.py backend/services/outreach_sender.py
git commit -m "feat(services): safe_send_email хелпер для ad-hoc outreach

Хелпер делает idempotent отправку через UniSender Go: pending-запись
до API-вызова, IntegrityError по unique(tx_id) защищает от дублей,
60s timeout на оборванные попытки.

Все будущие ad-hoc send-скрипты (типа send_pilot_*.py, send_batch_*.py)
обязаны ходить через эту функцию.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Задача 4: Эталонный send-скрипт

**Файлы:**
- Создать: `scripts/send_pilot.py`

- [ ] **Шаг 1: Создать `scripts/send_pilot.py`**

Если директории `scripts/` ещё нет — сначала создать её:
```bash
mkdir -p /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/scripts
```

```python
"""
Эталонный send-скрипт, использующий safe_send_email.

Использование:
    docker exec ai-sdr-backend python /app/scripts/send_pilot.py <ИНН> [--batch-id <id>]

Значения по умолчанию:
    --batch-id: 'pilot'
    template_version: значение из pain_verdict.pain_mapper_version

Берёт pitch_subject и pitch_body из enrichment.pain_verdict, шлёт
через safe_send_email (idempotent), при status='sent' обновляет
lead.stage='sent' и lead.last_outreach_at=NOW().

Пример из инцидента 2026-05-20:
    tx_id = '5904370029:v9.4:pilot' — при повторном запуске увидит,
    что запись со status='sent' уже есть в outreach_attempts, и выйдет
    без вызова UniSender API.

ВАЖНО: НЕ ОБЁРТЫВАТЬ ЭТОТ СКРИПТ В SSH RETRY-LOOP. Один проход.
Если упадёт — смотреть логи и читать enrichment.outreach_log + БД
outreach_attempts. См. memory/feedback_idempotent_send_pattern.md.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone

from loguru import logger

from backend.db.models import Lead, LeadStage
from backend.db.session import get_session
from backend.services.outreach_sender import safe_send_email


def main() -> int:
    parser = argparse.ArgumentParser(description="Idempotent pilot send")
    parser.add_argument("inn", help="ИНН лида в БД")
    parser.add_argument(
        "--batch-id",
        default="pilot",
        help="Идентификатор батча в tx_id (default: pilot)",
    )
    args = parser.parse_args()

    with get_session() as db:
        lead = db.get(Lead, args.inn)
        if lead is None:
            logger.error(f"Лид {args.inn} не найден в БД")
            return 1
        if not lead.email:
            logger.error(f"У лида {args.inn} нет email")
            return 1

        enr = lead.enrichment or {}
        pv = enr.get("pain_verdict") or {}
        subject = pv.get("pitch_subject")
        body = pv.get("pitch_body")
        template_version = pv.get("pain_mapper_version") or "unknown"
        if not subject or not body:
            logger.error(
                f"У лида {args.inn} нет pain_verdict.pitch_subject/pitch_body — "
                f"сначала запустите pain-mapper"
            )
            return 1

        tx_id = f"{args.inn}:{template_version}:{args.batch_id}"

        attempt = safe_send_email(
            db=db,
            lead_inn=args.inn,
            tx_id=tx_id,
            subject=subject,
            body=body,
            recipient_email=lead.email,
            recipient_name=lead.name,
            fio_director=lead.fio_director,
            template_version=template_version,
        )

        logger.info(
            f"send result: tx_id={tx_id} status={attempt.status} "
            f"job_id={attempt.provider_job_id}"
        )

        if attempt.status == "sent" and lead.stage != LeadStage.SENT.value:
            lead.stage = LeadStage.SENT.value
            lead.last_outreach_at = datetime.now(timezone.utc)
            db.commit()
            logger.info(f"Лид {args.inn} stage → sent")

        return 0 if attempt.status == "sent" else 2


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Шаг 2: Проверить синтаксис**

Запустить: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile scripts/send_pilot.py`
Ожидаем: exit code 0, вывод пустой.

- [ ] **Шаг 3: Закоммитить**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add scripts/send_pilot.py
git commit -m "feat(scripts): send_pilot.py — эталонная отправка через safe_send_email

Шаблон для всех будущих ad-hoc отправок. Использует idempotent
safe_send_email вместо ручного UniSender API + UPDATE.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Задача 5: Документация для будущих контрибьюторов

**Файлы:**
- Создать: `docs/sprint9_outreach_safety.md`

- [ ] **Шаг 1: Создать файл документации**

```markdown
# Sprint 9: Outreach Safety — Idempotent Send Pattern

## Кому это

Если ты пишешь любой ad-hoc send-скрипт (одноразовая отправка лиду или
батч на N компаний) — прочитай этот файл перед тем как тащить код в прод.

## Почему

2026-05-20, pilot АСОИК получил 3 копии одного и того же письма за 10
секунд из-за SQL-ошибки внутри SSH retry-loop. Подробности —
`.claude/projects/*/memory/project_asoik_triple_send_incident_20260520.md`.

После этого инцидента введён обязательный pattern для всех ad-hoc-отправок.

## Правило

ВСЕ send-скрипты ходят через `backend.services.outreach_sender.safe_send_email`.

Никакого прямого вызова `EmailUnisenderChannel().send()` в ad-hoc-скриптах.
Никакого ручного UPDATE leads SET stage='sent' без проверки
outreach_attempts.

## Шаблон

См. `scripts/send_pilot.py`. Скопируй, поменяй args, не трогай логику
вокруг safe_send_email.

## Формат tx_id

`f"{lead_inn}:{template_version}:{batch_id}"`

- `lead_inn` — ИНН лида, 10-12 цифр
- `template_version` — `v9.4` (или какая версия Pain-Mapper)
- `batch_id` — короткий слаг батча: `pilot`, `perm-20260520`, `moscow-pack-1`

Пример: `5904370029:v9.4:pilot-asoik-original`

## ЗАПРЕТЫ

1. НЕ запускать send-скрипты через `for i in 1 2 3; do ssh ... && break; done`.
   Один проход. Упало — читать логи, не повторять автоматически.
2. НЕ менять stage/last_outreach_at до того как safe_send_email вернул
   status='sent'. Иначе при ошибке UniSender лид окажется «отправленным»
   фактически без письма.
3. НЕ копировать pattern из /tmp/send_pilot_asoik.py (он удалён, был
   тот самый сломанный скрипт инцидента). Используй scripts/send_pilot.py.

## Smoke-test после деплоя

После того как миграция выкатана (`make -f deploy/Makefile deploy`):

```bash
# Шаг 1: Запустить send-скрипт для АСОИК (должен ничего не отправить,
# потому что есть backfill-запись со status='sent').
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py 5904370029 --batch-id pilot-asoik-original'
# Ожидаем: status=sent, job_id=1wPc6y-000mCR-CG1b, БЕЗ API-вызова.

# Шаг 2: Запустить для тестового адреса (если есть тестовый лид).
# Ожидаем: одна попытка, UniSender принимает (status=sent), новая
# запись в outreach_attempts.
```

## См. также

- `docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md` — design spec
- `docs/superpowers/plans/2026-05-20-idempotent-send-pattern.md` — implementation plan
- `.claude/projects/*/memory/feedback_idempotent_send_pattern.md` — общее правило
```

- [ ] **Шаг 2: Закоммитить**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add docs/sprint9_outreach_safety.md
git commit -m "docs: sprint9_outreach_safety.md — гайд по safe_send_email

Краткая инструкция для будущих контрибьюторов: как писать send-скрипты
после triple-send-инцидента 2026-05-20.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Задача 6: Деплой + миграция на VPS + smoke-тесты

**Файлы:** нет (только команды)

- [ ] **Шаг 1: Запушить в GitHub**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git push origin main
```

Ожидаем: 5 коммитов запушены (миграция + модель + сервис + скрипт + docs).

- [ ] **Шаг 2: Деплой на VPS**

```bash
ssh aidigitalservice-aisdr 'cd /home/aisdr/app && make -f deploy/Makefile deploy 2>&1'
```

Ожидаемый вывод (последние строки):
```
INFO  [alembic.runtime.migration] Running upgrade 20260513_1000 -> 20260520_0900, sprint 9 outreach safety
...
==> Deploy завершён. Проверь: make health
```

Если миграция не запустилась автоматически — прогнать руками:
```bash
ssh aidigitalservice-aisdr 'cd /home/aisdr/app && make -f deploy/Makefile migrate'
```

- [ ] **Шаг 3: Проверить, что таблица создана и бакфилл АСОИК на месте**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    rows = s.execute(text(\"SELECT lead_inn, tx_id, status, provider_job_id FROM outreach_attempts\")).fetchall()
    print(\"outreach_attempts строк:\", len(rows))
    for r in rows: print(r)
"'
```

Ожидаем: 1 строка:
```
outreach_attempts строк: 1
('5904370029', '5904370029:v9.4:pilot-asoik-original', 'sent', '1wPc6y-000mCR-CG1b')
```

- [ ] **Шаг 4: Smoke-тест 1 — повторный запуск send_pilot.py для АСОИК НЕ должен слать**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py 5904370029 --batch-id pilot-asoik-original 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Ожидаемый вывод:
```
safe_send_email: tx_id=5904370029:v9.4:pilot-asoik-original уже отправлен (job_id=1wPc6y-000mCR-CG1b), пропускаем
send result: tx_id=5904370029:v9.4:pilot-asoik-original status=sent job_id=1wPc6y-000mCR-CG1b
```

КРИТИЧНО: НЕ должно быть строки `UniSender Go: лид 5904370029 → отправлено`. Это значит что safe_send_email защитил и не пошёл в API.

- [ ] **Шаг 5: Smoke-тест 2 — новый tx_id шлёт реальное письмо на тестовый адрес**

Сначала добавим тестового лида с email = `m.gorbunov@aidigitalservice.ru` (внутренний домен, не дублирует никого реального):

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    s.execute(text(\"\"\"
        INSERT INTO leads (inn, name, stage, weights_version, features, enrichment, email, fio_director)
        VALUES (\x27TEST00001\x27, \x27ТЕСТ Idempotent Send\x27, \x27qualified\x27, \x27v2\x27, \x27{}\x27::jsonb,
                jsonb_build_object(\x27pain_verdict\x27, jsonb_build_object(
                    \x27pitch_subject\x27, \x27[TEST] safe_send_email smoke\x27,
                    \x27pitch_body\x27, \x27Тестовое письмо из smoke-теста idempotent send pattern. Не реагировать.\x27,
                    \x27pain_mapper_version\x27, \x27test\x27
                )),
                \x27m.gorbunov@aidigitalservice.ru\x27, \x27Тестовый Тест Тестович\x27)
        ON CONFLICT (inn) DO NOTHING
    \"\"\"))
    s.commit()
"'
```

Теперь запустить отправку:
```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py TEST00001 --batch-id smoke-1 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Ожидаем:
```
safe_send_email: создана pending tx_id=TEST00001:test:smoke-1
UniSender Go: лид TEST00001 → отправлено, job_id=<какой-то UUID>
safe_send_email: tx_id=TEST00001:test:smoke-1 → status=sent ...
send result: tx_id=TEST00001:test:smoke-1 status=sent job_id=<тот же UUID>
Лид TEST00001 stage → sent
```

- [ ] **Шаг 6: Smoke-тест 3 — повторный запуск smoke-1 НЕ должен слать снова**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py TEST00001 --batch-id smoke-1 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Ожидаем:
```
safe_send_email: tx_id=TEST00001:test:smoke-1 уже отправлен (job_id=<тот же UUID из шага 5>), пропускаем
send result: tx_id=TEST00001:test:smoke-1 status=sent job_id=<тот же UUID>
```

КРИТИЧНО: НЕТ строки `UniSender Go: лид TEST00001 → отправлено` — защита сработала.

- [ ] **Шаг 7: Cleanup тестового лида**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    s.execute(text(\"DELETE FROM outreach_attempts WHERE lead_inn = \x27TEST00001\x27\"))
    s.execute(text(\"DELETE FROM leads WHERE inn = \x27TEST00001\x27\"))
    s.commit()
    print(\"Cleanup OK\")
"'
```

- [ ] **Шаг 8: Финальная проверка — статистика outreach_attempts**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    rows = s.execute(text(\"SELECT status, COUNT(*) FROM outreach_attempts GROUP BY status\")).fetchall()
    for r in rows: print(r)
"'
```

Ожидаем: одна строка `('sent', 1)` — только бакфилл АСОИК остался.

---

## Self-Review

### 1. Покрытие spec

| Раздел spec | Покрыт задачей |
|---|---|
| Таблица `outreach_attempts` (схема) | Задача 1 (миграция), Задача 2 (ORM-модель) |
| State machine (4 статуса) | Задача 3 (safe_send_email обрабатывает все 4) |
| Алгоритм safe_send_email | Задача 3 (полная реализация) |
| Контракт для вызывающего кода | Задача 4 (scripts/send_pilot.py) |
| Бакфилл АСОИК | Задача 1 (INSERT в upgrade()) |
| Smoke-тесты | Задача 6 (Шаги 4-6) |
| Definition of Done из spec | Задача 6 закрывает все пункты |

### 2. Поиск плейсхолдеров

Нет "TBD", "implement later". Все code-блоки полные. Все команды конкретные. ✓

### 3. Согласованность типов

- `OutreachAttempt.status` — `String(16)`, значения `'pending'/'sent'/'failed'/'permanent_failure'` — используются одинаково в Задаче 1 (миграция), Задаче 2 (модель), Задаче 3 (хелпер), Задаче 4 (caller).
- `safe_send_email` сигнатура: keyword-only args (`*`), совпадает с вызовом в Задаче 4 (все аргументы по имени).
- `OutreachAttempt.provider_job_id` — то же имя везде в Задачах 1-3.
- Формат `tx_id` описан одинаково в Задаче 4, Задаче 5, smoke-тестах Задачи 6.

### 4. Edge cases

- Бакфилл-INSERT использует server-side `gen_random_uuid()` — это PostgreSQL extension. По умолчанию доступна в Postgres 13+, у нас 15+ на VPS — проблем не будет.
- В ORM `OutreachAttempt.id` имеет `default=uuid.uuid4` (Python-сторона) + `server_default=func.gen_random_uuid()` (БД). Конфликта нет: Python default срабатывает только при INSERT через ORM, INSERT в миграции идёт через `op.execute(raw SQL)` где используется `gen_random_uuid()`.

✓ План готов к исполнению.
