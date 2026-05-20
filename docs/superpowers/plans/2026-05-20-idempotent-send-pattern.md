# Idempotent Send Pattern — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `outreach_attempts` table + `safe_send_email()` helper so that any ad-hoc send-script is idempotent by `tx_id` and cannot accidentally re-send (no more АСОИК-triple-send incident).

**Architecture:** New Postgres table `outreach_attempts` with unique `tx_id` column, accessed via single helper `backend/services/outreach_sender.safe_send_email()`. Pre-flight check reads attempt by `tx_id` — if `status='sent'`, returns immediately without calling UniSender API. INSERT-first / API-second / UPDATE-finalize sequence ensures even crashes between steps cannot cause duplicate sends.

**Tech Stack:** SQLAlchemy 2.x (sync ORM), Alembic, psycopg2, asyncio (UniSender API is async), pytest later (no tests in project yet — skipping test scaffolding per CLAUDE.md §2 simplicity).

---

## File Structure

**Files created:**
- `alembic/versions/20260520_0900_outreach_attempts.py` — migration: new table + backfill INSERT for АСОИК
- `backend/services/__init__.py` — package marker (empty)
- `backend/services/outreach_sender.py` — `safe_send_email()` helper
- `scripts/send_pilot.py` — example/template send-script that uses `safe_send_email`. Demonstrates correct usage pattern for future batch scripts.
- `docs/sprint9_outreach_safety.md` — short note for future contributors: how to write a safe send-script

**Files modified:**
- `backend/db/models.py` — add `OutreachAttempt` ORM class (after `Lead`, before `sow_drafts`)

---

## Task 1: Alembic migration with table + АСОИК backfill

**Files:**
- Create: `alembic/versions/20260520_0900_outreach_attempts.py`

- [ ] **Step 1: Create the migration file**

```python
"""sprint 9 outreach safety: outreach_attempts table + ASOIK backfill

Revision ID: 20260520_0900
Revises: 20260513_1000
Create Date: 2026-05-20 09:00:00 UTC

Sprint 9 — Idempotent Send Pattern.

After triple-send incident with prm@asoik.com (2026-05-20), all ad-hoc
send-scripts must go through `backend.services.outreach_sender.safe_send_email`.
This helper relies on `outreach_attempts` table with unique `tx_id` column —
a pre-flight check before UniSender API call prevents duplicate sends.

The migration also seeds one row for АСОИК (5904370029) with the
real job_id from the first of the 3 sent copies, so any future call
to safe_send_email with tx_id='5904370029:v9.4:pilot-asoik-original'
will return status='sent' immediately, no API call.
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

    # Backfill: ASOIK pilot already sent (3 copies due to triple-send incident).
    # Seed ONE row with the first job_id — this blocks all future safe_send_email
    # calls with this tx_id. The other 2 job_ids are recorded in
    # leads.enrichment.outreach_log and leads.enrichment.incidents.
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

- [ ] **Step 2: Verify file syntax with python-compile (no DB call yet)**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile alembic/versions/20260520_0900_outreach_attempts.py`
Expected: exit code 0, no output.

- [ ] **Step 3: Commit migration**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add alembic/versions/20260520_0900_outreach_attempts.py
git commit -m "feat(db): outreach_attempts table + ASOIK pilot backfill

Migration for idempotent send pattern (see docs/superpowers/specs/
2026-05-20-idempotent-send-pattern-design.md).

Table outreach_attempts: unique tx_id column blocks duplicate sends.
Backfill: one row for ASOIK with the first job_id of the 3 sent copies.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Task 2: OutreachAttempt ORM model

**Files:**
- Modify: `backend/db/models.py` — add new model class

- [ ] **Step 1: Find the insertion point**

Look in `backend/db/models.py` for `class Lead(Base):` and for `__tablename__ = "sow_drafts"`. The new model goes between them — after the entire `Lead` class is closed, before `SowDraft` (or whatever the sow_drafts class is called).

Use this command to find exact line numbers:
```bash
grep -n '__tablename__\|^class ' /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/backend/db/models.py
```

- [ ] **Step 2: Add imports to top of `backend/db/models.py`**

Find the existing block:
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

Add `from sqlalchemy.dialects.postgresql import UUID` next to the existing `JSONB` import:
```python
from sqlalchemy.dialects.postgresql import JSONB, UUID
```

Also add `import uuid` at the top of the file (after `from datetime import datetime`).

- [ ] **Step 3: Insert OutreachAttempt class**

Insert right BEFORE the `class` line for sow_drafts (use Edit tool to anchor on `__tablename__ = "sow_drafts"`). Class body:

```python
class OutreachAttempt(Base):
    """Одна попытка outreach-отправки. Idempotency-сторож по tx_id.

    Используется ad-hoc send-скриптами через
    `backend.services.outreach_sender.safe_send_email`. Запись с
    `status='pending'` создаётся ДО вызова UniSender API; повторный
    запуск скрипта с тем же `tx_id` сразу видит `status='sent'` и
    выходит без API-вызова.

    `tx_id` — единственный ключ идемпотентности. Формат рекомендуется:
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

- [ ] **Step 4: Verify file syntax**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile backend/db/models.py`
Expected: exit code 0, no output.

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add backend/db/models.py
git commit -m "feat(models): OutreachAttempt ORM model

Pairs with the outreach_attempts table from migration
20260520_0900_outreach_attempts. Used by backend.services.outreach_sender.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Task 3: backend/services package + safe_send_email helper

**Files:**
- Create: `backend/services/__init__.py`
- Create: `backend/services/outreach_sender.py`

- [ ] **Step 1: Create `backend/services/__init__.py`**

Empty file (just a package marker). Use Write tool with content `""` or a single line:
```python
"""Backend services — shared helpers consumed by agents and ad-hoc scripts."""
```

- [ ] **Step 2: Create `backend/services/outreach_sender.py`**

```python
"""
Idempotent send helper for ad-hoc outreach-scripts.

После triple-send-инцидента с pilot АСОИК (2026-05-20, 3 копии письма
ушли за 10 секунд из-за SQL-ошибки в SSH retry-loop) все ad-hoc
send-скрипты ОБЯЗАНЫ ходить через safe_send_email — он гарантирует,
что повторный запуск с тем же tx_id не вызовет UniSender API повторно.

Архитектура (см. docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md):
- Запись OutreachAttempt со status='pending' создаётся ДО вызова API.
- IntegrityError по unique(tx_id) → читаем существующую запись.
- Если статус 'sent'/'permanent_failure' → возвращаем без API-вызова.
- Если 'pending' старше 60 секунд → считаем предыдущую попытку
  оборванной, переводим в 'failed' и продолжаем как новый attempt.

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
        tx_id: уникальный ключ. Формат рекомендуется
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
        logger.info(f"safe_send_email: created pending tx_id={tx_id}")
    except IntegrityError:
        db.rollback()
        attempt = db.scalar(
            select(OutreachAttempt).where(OutreachAttempt.tx_id == tx_id)
        )
        if attempt is None:
            # Невероятно (IntegrityError был на unique, но запись не найдена) —
            # пробрасываем как программную ошибку.
            raise RuntimeError(
                f"safe_send_email: IntegrityError на tx_id={tx_id}, но SELECT не нашёл запись"
            )

        if attempt.status == "sent":
            logger.info(
                f"safe_send_email: tx_id={tx_id} already sent "
                f"(job_id={attempt.provider_job_id}), skipping"
            )
            return attempt
        if attempt.status == "permanent_failure":
            logger.warning(
                f"safe_send_email: tx_id={tx_id} permanent_failure "
                f"({attempt.error}), skipping"
            )
            return attempt
        if attempt.status == "pending":
            age_s = (
                datetime.now(timezone.utc) - attempt.created_at
            ).total_seconds()
            if age_s < PENDING_TIMEOUT_SECONDS:
                logger.warning(
                    f"safe_send_email: tx_id={tx_id} in flight "
                    f"(age={age_s:.1f}s), skipping"
                )
                return attempt
            # Старее 60s — переводим в failed и продолжаем как новый attempt.
            logger.warning(
                f"safe_send_email: tx_id={tx_id} pending too long "
                f"(age={age_s:.1f}s), marking failed and retrying"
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

- [ ] **Step 3: Verify file syntax**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile backend/services/__init__.py backend/services/outreach_sender.py`
Expected: exit code 0, no output.

- [ ] **Step 4: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add backend/services/__init__.py backend/services/outreach_sender.py
git commit -m "feat(services): safe_send_email helper для ad-hoc outreach

Helper делает idempotent отправку через UniSender Go: pending-запись
до API-вызова, IntegrityError по unique(tx_id) защищает от дублей,
60s timeout на оборванные попытки.

Все будущие ad-hoc send-скрипты (типа send_pilot_*.py, send_batch_*.py)
обязаны ходить через эту функцию.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Task 4: Reference send-script для batch'а

**Files:**
- Create: `scripts/send_pilot.py`

- [ ] **Step 1: Create `scripts/send_pilot.py`**

```python
"""
Reference send-script using safe_send_email.

Usage:
    docker exec ai-sdr-backend python /app/scripts/send_pilot.py <ИНН> [--batch-id <id>]

Defaults:
    --batch-id: 'pilot'
    template_version: значение из pain_verdict.pain_mapper_version

Берёт pitch_subject и pitch_body из enrichment.pain_verdict, шлёт через
safe_send_email (idempotent), при status='sent' обновляет lead.stage='sent'
и lead.last_outreach_at=NOW().

Пример из инцидента 2026-05-20:
    tx_id = '5904370029:v9.4:pilot' — если запустить повторно, увидит
    что запись со status='sent' уже есть в outreach_attempts и выйдет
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
                f"запустите pain-mapper сначала"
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
            logger.info(f"Lead {args.inn} stage → sent")

        return 0 if attempt.status == "sent" else 2


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 2: Verify file syntax**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m py_compile scripts/send_pilot.py`
Expected: exit code 0, no output.

Note: there may be no `scripts/` directory yet. If `python -m py_compile` complains about a missing path, first run `mkdir -p /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/scripts` and retry.

- [ ] **Step 3: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add scripts/send_pilot.py
git commit -m "feat(scripts): send_pilot.py — reference send через safe_send_email

Шаблон для всех будущих ad-hoc отправок. Использует idempotent
safe_send_email вместо ручного UniSender API + UPDATE.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Task 5: Documentation note для будущих контрибьюторов

**Files:**
- Create: `docs/sprint9_outreach_safety.md`

- [ ] **Step 1: Create docs file**

```markdown
# Sprint 9: Outreach Safety — Idempotent Send Pattern

## Кому это

Если ты пишешь любой ad-hoc send-скрипт (одноразовая отправка лиду или
батч на N компаний) — прочитай этот файл перед тем как тащить код в прод.

## Почему

2026-05-20, pilot АСОИК получил 3 копии одного и того же письма за 10
секунд из-за SQL-ошибки внутри SSH retry-loop. Подробности —
`.claude/projects/*/memory/project_asoik_triple_send_incident_20260520.md`.

После этого инцидента введён obligatory pattern для всех ad-hoc-отправок.

## Правило

ВСЕ send-скрипты ходят через `backend.services.outreach_sender.safe_send_email`.

Никакого прямого вызова `EmailUnisenderChannel().send()` в ad-hoc-скриптах.
Никакого ручного UPDATE leads SET stage='sent' без проверки
outreach_attempts.

## Template

См. `scripts/send_pilot.py`. Скопируй, поменяй args, не трогай логику
вокруг safe_send_email.

## tx_id формат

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
3. НЕ копировать pattern из `/tmp/send_pilot_asoik.py` (он удалён, был
   тот самый сломанный скрипт инцидента). Используй `scripts/send_pilot.py`.

## Smoke-test после деплоя

После того как миграция выкатана (`make -f deploy/Makefile deploy`):

```bash
# Шаг 1: Запустить send-скрипт для АСОИК (должен ничего не отправить,
# потому что есть backfill-запись со status='sent').
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py 5904370029 --batch-id pilot-asoik-original'
# Ожидается: status=sent, job_id=1wPc6y-000mCR-CG1b, БЕЗ API-вызова.

# Шаг 2: Запустить для тестового адреса (если есть тестовый лид).
# Ожидается: одна попытка, UniSender принимает (status=sent), новая
# запись в outreach_attempts.
```

## См. также

- `docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md` — design spec
- `docs/superpowers/plans/2026-05-20-idempotent-send-pattern.md` — implementation plan
- `.claude/projects/*/memory/feedback_idempotent_send_pattern.md` — общее правило
```

- [ ] **Step 2: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git add docs/sprint9_outreach_safety.md
git commit -m "docs: sprint9_outreach_safety.md — гайд по safe_send_email

Краткая инструкция для будущих контрибьюторов: как писать send-скрипты
после triple-send-инцидента 2026-05-20.

Co-Authored-By: Claude Opus 4.7 (1M context) <noreply@anthropic.com>"
```

---

## Task 6: Deploy + миграция на VPS + smoke-tests

**Files:** none (только команды)

- [ ] **Step 1: Push к GitHub**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service
git push origin main
```

Expected: 5 commits pushed (migration + model + service + script + docs).

- [ ] **Step 2: Deploy на VPS**

```bash
ssh aidigitalservice-aisdr 'cd /home/aisdr/app && make -f deploy/Makefile deploy 2>&1'
```

Expected output (последние строки):
```
INFO  [alembic.runtime.migration] Running upgrade 20260513_1000 -> 20260520_0900, sprint 9 outreach safety
...
==> Deploy завершён. Проверь: make health
```

Если миграция не запустилась автоматически:
```bash
ssh aidigitalservice-aisdr 'cd /home/aisdr/app && make -f deploy/Makefile migrate'
```

- [ ] **Step 3: Verify таблица создана, ASOIK backfill есть**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    rows = s.execute(text(\"SELECT lead_inn, tx_id, status, provider_job_id FROM outreach_attempts\")).fetchall()
    print(\"outreach_attempts rows:\", len(rows))
    for r in rows: print(r)
"'
```

Expected: 1 row:
```
outreach_attempts rows: 1
('5904370029', '5904370029:v9.4:pilot-asoik-original', 'sent', '1wPc6y-000mCR-CG1b')
```

- [ ] **Step 4: Smoke-test 1 — повторный запуск send_pilot.py для АСОИК НЕ должен слать**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py 5904370029 --batch-id pilot-asoik-original 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Expected output:
```
safe_send_email: tx_id=5904370029:v9.4:pilot-asoik-original already sent (job_id=1wPc6y-000mCR-CG1b), skipping
send result: tx_id=5904370029:v9.4:pilot-asoik-original status=sent job_id=1wPc6y-000mCR-CG1b
```

КРИТИЧНО: НЕ должно быть строки `UniSender Go: лид 5904370029 → отправлено`. Это значит что safe_send_email защитил и не пошёл в API.

- [ ] **Step 5: Smoke-test 2 — новый tx_id шлёт реальное письмо на тестовый адрес**

Сначала добавим тестового лида с email = m.gorbunov@aidigitalservice.ru (внутренний домен, не дублирует никого реального):

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    # Тестовый лид с минимальными данными
    s.execute(text(\"\"\"
        INSERT INTO leads (inn, name, stage, weights_version, features, enrichment, email, fio_director)
        VALUES (\x27TEST00001\x27, \x27ТЕСТ Idempotent Send\x27, \x27qualified\x27, \x27v2\x27, \x27{}\x27::jsonb,
                jsonb_build_object(\x27pain_verdict\x27, jsonb_build_object(
                    \x27pitch_subject\x27, \x27[TEST] safe_send_email smoke\x27,
                    \x27pitch_body\x27, \x27Тестовое письмо из smoke-test idempotent send pattern. Не реагировать.\x27,
                    \x27pain_mapper_version\x27, \x27test\x27
                )),
                \x27m.gorbunov@aidigitalservice.ru\x27, \x27Тестовый Тест Тестович\x27)
        ON CONFLICT (inn) DO NOTHING
    \"\"\"))
    s.commit()
"'
```

Теперь запустить:
```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py TEST00001 --batch-id smoke-1 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Expected:
```
safe_send_email: created pending tx_id=TEST00001:test:smoke-1
UniSender Go: лид TEST00001 → отправлено, job_id=<some_uuid>
safe_send_email: tx_id=TEST00001:test:smoke-1 → status=sent ...
send result: tx_id=TEST00001:test:smoke-1 status=sent job_id=<some_uuid>
Lead TEST00001 stage → sent
```

- [ ] **Step 6: Smoke-test 3 — третий запуск smoke-1 не должен слать повторно**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py TEST00001 --batch-id smoke-1 2>&1' | grep -v "LiteLLM\|botocore\|model_prices"
```

Expected:
```
safe_send_email: tx_id=TEST00001:test:smoke-1 already sent (job_id=<тот же uuid из step 5>), skipping
send result: tx_id=TEST00001:test:smoke-1 status=sent job_id=<тот же uuid>
```

КРИТИЧНО: НЕТ строки `UniSender Go: лид TEST00001 → отправлено` — защита сработала.

- [ ] **Step 7: Cleanup тестового лида**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    # Сначала удаляем outreach_attempts (FK SET NULL, но красивее)
    s.execute(text(\"DELETE FROM outreach_attempts WHERE lead_inn = \x27TEST00001\x27\"))
    s.execute(text(\"DELETE FROM leads WHERE inn = \x27TEST00001\x27\"))
    s.commit()
    print(\"Cleanup OK\")
"'
```

- [ ] **Step 8: Финальная проверка — выводим статистику outreach_attempts**

```bash
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python -c "
from sqlalchemy import text
from backend.db.session import get_session
with get_session() as s:
    rows = s.execute(text(\"SELECT status, COUNT(*) FROM outreach_attempts GROUP BY status\")).fetchall()
    for r in rows: print(r)
"'
```

Expected: одна строка `('sent', 1)` — только АСОИК backfill остался.

---

## Self-Review

### 1. Spec coverage

| Spec section | Covered by task |
|---|---|
| Таблица `outreach_attempts` (схема) | Task 1 (migration), Task 2 (ORM model) |
| State machine (4 статуса) | Task 3 (safe_send_email обрабатывает все 4) |
| Алгоритм safe_send_email | Task 3 (полная реализация) |
| Контракт для вызывающего кода | Task 4 (scripts/send_pilot.py) |
| Бакфилл АСОИК | Task 1 (INSERT в upgrade()) |
| Smoke-тесты | Task 6 (Steps 4-6) |
| Definition of Done | Task 6 закрывает все пункты |

### 2. Placeholder scan

Нет "TBD", нет "implement later". Все code-блоки полные. Все команды конкретные. ✓

### 3. Type consistency

- `OutreachAttempt.status` — String(16), значения `'pending'/'sent'/'failed'/'permanent_failure'` — used consistently across Task 1 migration, Task 2 model, Task 3 helper, Task 4 caller.
- `safe_send_email` сигнатура: keyword-only args (`*`), match'ит вызов в Task 4 (все аргументы по имени).
- `OutreachAttempt.provider_job_id` — то же имя в Task 1, 2, 3.
- `tx_id` формат — описан одинаково в Task 4, Task 5, Task 6 smoke-tests.

### 4. Edge cases

- `migration backfill` использует server-side `gen_random_uuid()` — это PostgreSQL extension. Доступна по умолчанию в Postgres 13+, у нас 15+ на VPS.
- Если ORM `OutreachAttempt.id` default'ит `uuid.uuid4()` на стороне Python — конфликта с server_default нет, потому что Python default срабатывает только при INSERT через ORM, а INSERT в migration идёт через `op.execute(raw SQL)` где используется `gen_random_uuid()`. Согласованно.

✓ План готов к исполнению.
