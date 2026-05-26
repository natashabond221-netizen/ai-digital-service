# Re-engagement Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Один cron-агент раз в час дожимает молчащих лидов в окне 48-72ч одним коротким follow-up'ом. UniSender Go webhook сохраняет события opened/clicked/bounced/spam_complaint в новую таблицу `email_events`. Идемпотентность через `enrichment.reengagement_log` и `outreach_attempts.is_reengagement`.

**Architecture:** Подход A из brainstorming 2026-05-25 — один агент по трём сегментам (opened/clicked/no_event), один шаблон, источник истины — стадия лида + `email_events`. Webhook валидирует HMAC и пишет события идемпотентно (PK = event_id). Cron-агент фильтрует кандидатов SQL'ем и шлёт через существующий `safe_send_email` (Sprint 9).

**Tech Stack:** FastAPI (webhook), SQLAlchemy 2.0 (модель), Alembic (миграция), Postgres 16 (TIMESTAMPTZ, JSONB, partial index), loguru (логи), pytest + TestClient (тесты), cron.d (планировщик), python-dotenv (config).

**Spec:** `docs/superpowers/specs/2026-05-25-re-engagement-agent-design.md`

---

## File Structure

**Создаём:**
- `backend/agents/re_engagement/__init__.py` — пустой пакетный init
- `backend/agents/re_engagement/templates.py` — `REENGAGEMENT_VERSION`, `_normalize_subject`, `render_followup`
- `backend/agents/re_engagement/runner.py` — cron-entrypoint: фильтр кандидатов, рассылка, heartbeat
- `alembic/versions/20260525_1200_reengagement.py` — миграция: `email_events` + `is_reengagement`
- `deploy/cron.d/ai-sdr-reengage` — cron-файл по образцу `ai-sdr-backup`
- Тесты:
  - `tests/test_reengage_subject.py`
  - `tests/test_reengage_template.py`
  - `tests/test_reengage_classify_trigger.py`
  - `tests/test_unisender_webhook_parsing.py`
  - `tests/test_email_events_idempotent.py`
  - `tests/test_unisender_webhook_endpoint.py`
  - `tests/test_reengage_runner_query.py`

**Модифицируем:**
- `backend/db/models.py` — добавить класс `EmailEvent` + поле `OutreachAttempt.is_reengagement`
- `backend/core/settings.py` — 4 новых поля Settings
- `backend/api/webhooks.py` — добавить `POST /webhooks/unisender-event` + helper'ы парсинга и HMAC
- `backend/services/outreach_sender.py` — добавить опциональный параметр `is_reengagement: bool = False` в `safe_send_email`

**Не трогаем:** Pain-Mapper, Briefer, SoW, Tilda webhook, `LeadStage` enum (вариант B — стадии чистые).

---

## Task 1: Skeleton + конфиг (без логики)

**Files:**
- Modify: `backend/core/settings.py` (добавить поля Settings)
- Create: `backend/agents/re_engagement/__init__.py` (пустой)
- Create: `backend/agents/re_engagement/templates.py` (с константой VERSION)
- Test: `tests/test_reengage_template.py` (только smoke на import)

- [ ] **Step 1.1: Добавить поля в Settings**

В `backend/core/settings.py`, в классе `Settings`, после блока с `tilda_webhook_secret` и `audit_hmac_secret` добавить:

```python
    # ==================== Sprint 12: Re-engagement Agent ====================
    # HMAC-секрет для проверки подписи UniSender Go webhook'а. Если не задан —
    # endpoint POST /webhooks/unisender-event отдаёт 503. Точное имя header'а
    # настраивается отдельно (UniSender может слать X-Sender-Signature,
    # Authorization или другое — зависит от настройки в админке).
    unisender_webhook_secret: str | None = None
    unisender_webhook_header_name: str = "X-Sender-Signature"

    # Re-engagement cron: kill-switch. По умолчанию OFF, чтобы первый деплой
    # прошёл без массовых рассылок. Включается отдельной операцией после
    # smoke-теста (см. Roll-out в spec).
    reengagement_enabled: bool = False
    # Лимит писем за один тик cron'а — защита от «лавины» если накопилась
    # очередь после простоя. 50 в час = до 1200 в сутки, что для одного
    # человека-оператора (Sprint 8 Delivery Pipeline ещё не запущен) более
    # чем достаточно.
    reengagement_hourly_limit: int = 50
```

- [ ] **Step 1.2: Создать пакет `re_engagement`**

`backend/agents/re_engagement/__init__.py`:

```python
"""Re-engagement Agent — Sprint 12.

Раз в час дожимает молчащих лидов в окне 48-72ч после первой отправки.
См. docs/superpowers/specs/2026-05-25-re-engagement-agent-design.md.
"""
```

- [ ] **Step 1.3: Создать `templates.py` с константой версии**

`backend/agents/re_engagement/templates.py`:

```python
"""Шаблон follow-up'а для Re-engagement Agent.

Версионирование по аналогии с PAIN_MAPPER_VERSION. При изменении текста
ОБЯЗАТЕЛЬНО bump'нуть REENGAGEMENT_VERSION — это уйдёт в
enrichment.reengagement_log.version и template_version
outreach_attempts, чтобы при A/B-анализе сегментировать.
"""
from __future__ import annotations

REENGAGEMENT_VERSION = "v1"
```

- [ ] **Step 1.4: Smoke-тест на import**

`tests/test_reengage_template.py`:

```python
"""Re-engagement template — smoke. Логика будет в Task 3."""
from __future__ import annotations


def test_module_imports() -> None:
    from backend.agents.re_engagement import templates
    assert templates.REENGAGEMENT_VERSION == "v1"
```

Run: `pytest tests/test_reengage_template.py -v`
Expected: PASS (1 passed).

- [ ] **Step 1.5: Smoke-тест на новые поля Settings**

Расширить `tests/test_reengage_template.py`:

```python
def test_new_settings_defaults() -> None:
    from backend.core.settings import settings
    assert settings.unisender_webhook_header_name == "X-Sender-Signature"
    assert settings.reengagement_enabled is False
    assert settings.reengagement_hourly_limit == 50
```

Run: `pytest tests/test_reengage_template.py -v`
Expected: PASS (2 passed).

- [ ] **Step 1.6: Commit**

```bash
git add backend/core/settings.py backend/agents/re_engagement/__init__.py backend/agents/re_engagement/templates.py tests/test_reengage_template.py
git commit -m "feat(reengage): скелет пакета + 4 поля в Settings"
```

---

## Task 2: `_normalize_subject` (защита от Re: Re: Re:)

**Files:**
- Modify: `backend/agents/re_engagement/templates.py`
- Create: `tests/test_reengage_subject.py`

- [ ] **Step 2.1: Написать failing-тесты**

`tests/test_reengage_subject.py`:

```python
"""_normalize_subject: всегда ровно один `Re: ` префикс."""
from __future__ import annotations

import pytest

from backend.agents.re_engagement.templates import _normalize_subject


@pytest.mark.parametrize(
    ("inp", "out"),
    [
        ("Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("Re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("RE: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("Re: Re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("RE:RE: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("re : Тема", "Re: Тема"),
        ("  Re:   Тема   ", "Re: Тема   "),  # ведущие пробелы съели, хвостовые оставили
    ],
)
def test_normalize_subject(inp: str, out: str) -> None:
    assert _normalize_subject(inp) == out


def test_normalize_subject_empty_string() -> None:
    # Пустая тема — теоретически возможно, если outreach_attempts.subject
    # не был записан. Не падаем — отдаём "Re: ".
    assert _normalize_subject("") == "Re: "
```

- [ ] **Step 2.2: Запустить — должен fail**

Run: `pytest tests/test_reengage_subject.py -v`
Expected: FAIL — `ImportError: cannot import name '_normalize_subject'`.

- [ ] **Step 2.3: Реализовать `_normalize_subject`**

Добавить в `backend/agents/re_engagement/templates.py`:

```python
import re

# Срезает любое количество "Re:" / "RE:" / "re:" в начале, в любом регистре,
# с произвольными пробелами вокруг двоеточия и между префиксами.
_RE_PREFIX_PATTERN = re.compile(r"^(?:\s*re\s*:\s*)+", re.IGNORECASE)


def _normalize_subject(original: str) -> str:
    """Гарантирует ровно один `Re: ` префикс в начале темы.

    Args:
        original: исходный subject (например, из outreach_attempts.subject
            последней отправки этому лиду).

    Returns:
        Строка вида `Re: <тема>`. Если исходная тема уже была `Re: X`,
        `RE:RE: X` и т.п. — все префиксы удаляются, добавляется один.
    """
    stripped = _RE_PREFIX_PATTERN.sub("", original)
    return f"Re: {stripped}"
```

- [ ] **Step 2.4: Запустить — должен pass**

Run: `pytest tests/test_reengage_subject.py -v`
Expected: PASS (9 passed).

- [ ] **Step 2.5: Commit**

```bash
git add backend/agents/re_engagement/templates.py tests/test_reengage_subject.py
git commit -m "feat(reengage): _normalize_subject — защита от Re: Re: Re:"
```

---

## Task 3: `render_followup` (рендеринг тела)

**Files:**
- Modify: `backend/agents/re_engagement/templates.py`
- Modify: `tests/test_reengage_template.py`

- [ ] **Step 3.1: Написать failing-тесты**

Дописать в `tests/test_reengage_template.py`:

```python
def test_render_followup_with_fio() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Михаил Геннадьевич Иванов"

    subject, body = render_followup(_Lead(), "Как оптимизировать учёт материалов?")

    assert subject == "Re: Как оптимизировать учёт материалов?"
    # Приветствие — формат "Имя Отчество, добрый день." (см. feedback_pitch_greeting)
    assert body.startswith("Михаил Геннадьевич, добрый день.\n\n")
    assert "Пишу уточнить — удалось посмотреть расчёт?" in body
    assert "не сейчас" in body
    assert body.endswith("\nМихаил\n") or body.endswith("\nМихаил")
    # Никаких эмодзи, никаких регалий, никаких PS-ссылок
    assert "https://" not in body
    assert "P.S." not in body and "PS:" not in body


def test_render_followup_without_fio() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = None

    subject, body = render_followup(_Lead(), "Тема")

    assert subject == "Re: Тема"
    assert body.startswith("Добрый день.\n\n")
    # НЕ должно быть "Уважаемый коллега" или "Здравствуйте, коллега"
    assert "коллега" not in body.lower()


def test_render_followup_strips_existing_re_prefix() -> None:
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Иван Иванович Иванов"

    subject, _ = render_followup(_Lead(), "Re: Re: Тема")
    assert subject == "Re: Тема"


def test_render_followup_extracts_name_otchestvo_only() -> None:
    """Из ФИО берём только Имя Отчество (без фамилии)."""
    from backend.agents.re_engagement.templates import render_followup

    class _Lead:
        inn = "5904370029"
        fio_director = "Петров Пётр Петрович"  # стандартный порядок "Фамилия Имя Отчество"

    _, body = render_followup(_Lead(), "Тема")
    # Берём элементы 1 и 2 (Имя Отчество), не "Петров Пётр"
    assert body.startswith("Пётр Петрович, добрый день.")
```

- [ ] **Step 3.2: Запустить — должен fail**

Run: `pytest tests/test_reengage_template.py -v`
Expected: FAIL — `ImportError: cannot import name 'render_followup'`.

- [ ] **Step 3.3: Реализовать `render_followup` + helper**

Добавить в `backend/agents/re_engagement/templates.py`:

```python
from typing import Protocol


class _LeadLike(Protocol):
    """Минимальный контракт лида, нужный для рендеринга. Используем
    Protocol чтобы не тащить SQLAlchemy в этот файл — упростит тесты."""

    fio_director: str | None


def _extract_name_otchestvo(fio: str) -> str | None:
    """Из `Фамилия Имя Отчество` берёт `Имя Отчество`.

    Парсер из Hunter'а кладёт ФИО в порядке "Фамилия Имя Отчество"
    (см. backend/sources/dadata, поле management.name).

    Returns:
        "Имя Отчество" или None если строка короче 2 слов / пустая.
    """
    parts = (fio or "").split()
    if len(parts) < 3:
        return None
    return f"{parts[1]} {parts[2]}"


_BODY_TEMPLATE = (
    "{greeting}\n"
    "\n"
    "Пишу уточнить — удалось посмотреть расчёт?\n"
    "\n"
    "Если тема сейчас не актуальна, просто ответьте «не сейчас» — "
    "я больше не буду беспокоить. Если интересно, но не было времени, я подожду.\n"
    "\n"
    "Михаил\n"
)


def render_followup(lead: _LeadLike, original_subject: str) -> tuple[str, str]:
    """Рендерит (subject, body) для re-engagement письма.

    Args:
        lead: лид с возможно заполненным fio_director.
        original_subject: subject первого pitch'а (берётся из
            outreach_attempts.subject последней отправки).

    Returns:
        (subject, body) — оба plain-text. См. spec, секция 4.
    """
    subject = _normalize_subject(original_subject)
    name_oto = _extract_name_otchestvo(lead.fio_director) if lead.fio_director else None
    greeting = f"{name_oto}, добрый день." if name_oto else "Добрый день."
    body = _BODY_TEMPLATE.format(greeting=greeting)
    return subject, body
```

- [ ] **Step 3.4: Запустить — должен pass**

Run: `pytest tests/test_reengage_template.py -v`
Expected: PASS (все 6 тестов в файле).

- [ ] **Step 3.5: Commit**

```bash
git add backend/agents/re_engagement/templates.py tests/test_reengage_template.py
git commit -m "feat(reengage): render_followup v1 — короткий plain-text шаблон"
```

---

## Task 4: Миграция БД (email_events + is_reengagement)

**Files:**
- Create: `alembic/versions/20260525_1200_reengagement.py`
- Modify: `backend/db/models.py`

- [ ] **Step 4.1: Создать миграцию**

`alembic/versions/20260525_1200_reengagement.py`:

```python
"""sprint 12 reengagement: email_events table + outreach_attempts.is_reengagement

Revision ID: 20260525_1200
Revises: 20260525_0500
Create Date: 2026-05-25 12:00:00 UTC

Sprint 12 — Re-engagement Agent.

Webhook /webhooks/unisender-event сохраняет события UniSender Go
(delivered/opened/clicked/bounced/spam_complaint и т.д.) в email_events
с идемпотентностью по event_id (PK). is_reengagement на outreach_attempts
помечает дожимы для аналитики (главная идемпотентность — через
enrichment.reengagement_log).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260525_1200"
down_revision: Union[str, None] = "20260525_0500"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "email_events",
        sa.Column("event_id", sa.String(length=64), primary_key=True),
        sa.Column(
            "inn",
            sa.String(length=12),
            sa.ForeignKey("leads.inn", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider_message_id", sa.String(length=64), nullable=True),
        sa.Column("event_type", sa.String(length=32), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "payload",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "event_type IN ("
            "'delivered','opened','clicked','bounced',"
            "'unsubscribed','spam_complaint','soft_bounced','hard_bounced'"
            ")",
            name="email_events_event_type_check",
        ),
    )
    op.create_index(
        "ix_email_events_inn_event_at",
        "email_events",
        ["inn", sa.text("event_at DESC")],
    )
    op.create_index(
        "ix_email_events_type_at",
        "email_events",
        ["event_type", sa.text("event_at DESC")],
    )

    op.add_column(
        "outreach_attempts",
        sa.Column(
            "is_reengagement",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_outreach_attempts_lead_reengagement",
        "outreach_attempts",
        ["lead_inn", "is_reengagement"],
        postgresql_where=sa.text("is_reengagement = true"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_outreach_attempts_lead_reengagement",
        table_name="outreach_attempts",
    )
    op.drop_column("outreach_attempts", "is_reengagement")

    op.drop_index("ix_email_events_type_at", table_name="email_events")
    op.drop_index("ix_email_events_inn_event_at", table_name="email_events")
    op.drop_table("email_events")
```

- [ ] **Step 4.2: Добавить модель `EmailEvent` в `backend/db/models.py`**

В конец файла (после последней модели, перед закрывающими вспомогательными классами если они есть):

```python
class EmailEvent(Base):
    """Событие UniSender Go (delivered/opened/clicked/bounced/...).

    Sprint 12. Источник — webhook POST /webhooks/unisender-event.
    Идемпотентность — через event_id (PK), на конфликтах
    INSERT ... ON CONFLICT DO NOTHING.

    На bounce/spam_complaint webhook может поменять lead.stage → LOST,
    но ТОЛЬКО для лидов в ранних стадиях (sent/discovered/pitched).
    Re-engagement Agent читает email_events чтобы:
      1) фильтровать "мёртвые" адреса (hard_bounced/spam_complaint/
         unsubscribed) — таких НЕ дожимаем;
      2) для телеметрии заносить trigger_event в reengagement_log.
    """
    __tablename__ = "email_events"

    event_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    inn: Mapped[str] = mapped_column(
        String(12),
        ForeignKey("leads.inn", ondelete="CASCADE"),
        nullable=False,
    )
    provider_message_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False)
    event_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        server_default=text("'{}'::jsonb"),
        nullable=False,
    )

    __table_args__ = (
        CheckConstraint(
            "event_type IN ("
            "'delivered','opened','clicked','bounced',"
            "'unsubscribed','spam_complaint','soft_bounced','hard_bounced'"
            ")",
            name="email_events_event_type_check",
        ),
        Index("ix_email_events_inn_event_at", "inn", text("event_at DESC")),
        Index("ix_email_events_type_at", "event_type", text("event_at DESC")),
    )
```

Если в `models.py` не импортированы `CheckConstraint` / `text` / `JSONB` / `Any` — добавить в существующие импорты сверху файла. Проверить (`grep "CheckConstraint\|from typing\|JSONB\|from sqlalchemy import" backend/db/models.py`) и дописать только недостающее.

- [ ] **Step 4.3: Добавить поле `is_reengagement` в `OutreachAttempt`**

В `backend/db/models.py`, в классе `OutreachAttempt` после поля `sent_at`:

```python
    is_reengagement: Mapped[bool] = mapped_column(
        Boolean,
        server_default=text("false"),
        nullable=False,
    )
```

Если `Boolean` не импортирован — добавить в `from sqlalchemy import ...` строку.

- [ ] **Step 4.4: Прокатить миграцию локально**

Run: `alembic upgrade head`
Expected: вывод `Running upgrade 20260525_0500 -> 20260525_1200, sprint 12 reengagement: ...`.

Run: `psql $DATABASE_URL -c "\d email_events"`
Expected: видим таблицу с 7 колонками, PK на event_id, CHECK на event_type, 2 индекса.

Run: `psql $DATABASE_URL -c "\d outreach_attempts"` (фрагмент)
Expected: колонка `is_reengagement boolean NOT NULL DEFAULT false`, partial index `ix_outreach_attempts_lead_reengagement`.

- [ ] **Step 4.5: Sanity-тест — модель импортируется и таблица видна SQLAlchemy**

`tests/test_email_events_idempotent.py`:

```python
"""Идемпотентность email_events по event_id (PK).

Тест-фикстура поднимает sqlite-память; в проде Postgres, но семантика
ON CONFLICT (event_id) DO NOTHING / IntegrityError на PK совпадает.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.models import Base, EmailEvent, Lead, LeadStage


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Lead(inn="1234567890", name="Тест ООО", stage=LeadStage.SENT))
        s.commit()
        yield s


def test_email_event_inserts(db: Session) -> None:
    db.add(
        EmailEvent(
            event_id="uns_evt_001",
            inn="1234567890",
            event_type="opened",
            event_at=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
        )
    )
    db.commit()
    assert db.get(EmailEvent, "uns_evt_001") is not None


def test_email_event_duplicate_event_id_raises(db: Session) -> None:
    db.add(
        EmailEvent(
            event_id="uns_evt_002",
            inn="1234567890",
            event_type="opened",
            event_at=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
        )
    )
    db.commit()
    db.add(
        EmailEvent(
            event_id="uns_evt_002",  # тот же event_id
            inn="1234567890",
            event_type="clicked",
            event_at=datetime(2026, 5, 25, 12, 1, tzinfo=timezone.utc),
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
```

Run: `pytest tests/test_email_events_idempotent.py -v`
Expected: PASS (2 passed). Это подтверждает что модель корректно описана и PK работает.

- [ ] **Step 4.6: Commit**

```bash
git add alembic/versions/20260525_1200_reengagement.py backend/db/models.py tests/test_email_events_idempotent.py
git commit -m "feat(db): email_events + outreach_attempts.is_reengagement (Sprint 12)"
```

---

## Task 5: Парсинг UniSender webhook (pure-функции)

> **Update 2026-05-25:** изначально Task 5 включал HMAC-валидацию. Обнаружено, что Sprint 4 уже имеет endpoint `/webhooks/unisender` с **статическим X-Auth-Token** (settings.unisender_webhook_secret). Решено в варианте C: расширяем существующий endpoint, HMAC не делаем. HMAC-функция и её тесты удалены коммитом `5726492`. Ниже — что осталось в Task 5.


**Files:**
- Modify: `backend/api/webhooks.py`
- Create: `tests/test_unisender_webhook_parsing.py`

- [ ] **Step 5.1: Написать failing-тесты на парсинг**

`tests/test_unisender_webhook_parsing.py`:

```python
"""Парсинг batch'а UniSender Go events. Чистая функция, без БД."""
from __future__ import annotations

from backend.api.webhooks import _parse_unisender_batch


def test_parse_unisender_batch_one_opened() -> None:
    payload = {
        "events_by_user": [{
            "user_id": 12345,
            "events": [{
                "event_id": "uns_evt_001",
                "event_name": "opened",
                "event_data": {
                    "metadata": {"inn": "5904370029"},
                    "job_id": "job_xyz",
                    "email": "prm@asoik.com",
                    "delivery_info": {
                        "delivery_subevent_timestamp": 1717012345,
                        "user_agent": "Mozilla/5.0",
                    },
                },
            }],
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert len(parsed) == 1
    ev = parsed[0]
    assert ev["event_id"] == "uns_evt_001"
    assert ev["inn"] == "5904370029"
    assert ev["event_type"] == "opened"
    assert ev["provider_message_id"] == "job_xyz"
    assert ev["event_at"].tzinfo is not None  # TZ-aware


def test_parse_unisender_batch_orphan_no_inn() -> None:
    """Событие без metadata.inn — пропускаем, не падаем."""
    payload = {
        "events_by_user": [{
            "events": [{
                "event_id": "uns_evt_orphan",
                "event_name": "opened",
                "event_data": {"job_id": "job_xyz"},  # нет metadata.inn
            }]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert parsed == []


def test_parse_unisender_batch_unknown_event_type_skipped() -> None:
    """Незнакомый event_name — пропускаем, не падаем (CHECK в БД защитит)."""
    payload = {
        "events_by_user": [{
            "events": [{
                "event_id": "uns_evt_weird",
                "event_name": "some_future_unisender_event",
                "event_data": {"metadata": {"inn": "5904370029"}, "job_id": "j"},
            }]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert parsed == []


def test_parse_unisender_batch_multiple_events() -> None:
    payload = {
        "events_by_user": [{
            "events": [
                {
                    "event_id": "e1",
                    "event_name": "delivered",
                    "event_data": {
                        "metadata": {"inn": "1111111111"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012300},
                    },
                },
                {
                    "event_id": "e2",
                    "event_name": "opened",
                    "event_data": {
                        "metadata": {"inn": "1111111111"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012400},
                    },
                },
                {
                    "event_id": "e3",
                    "event_name": "hard_bounced",
                    "event_data": {
                        "metadata": {"inn": "2222222222"},
                        "delivery_info": {"delivery_subevent_timestamp": 1717012500},
                    },
                },
            ]
        }]
    }
    parsed = _parse_unisender_batch(payload)
    assert [e["event_id"] for e in parsed] == ["e1", "e2", "e3"]
    assert [e["event_type"] for e in parsed] == ["delivered", "opened", "hard_bounced"]


def test_parse_unisender_batch_empty_payload() -> None:
    assert _parse_unisender_batch({}) == []
    assert _parse_unisender_batch({"events_by_user": []}) == []
    assert _parse_unisender_batch({"events_by_user": [{"events": []}]}) == []
```

- [ ] **Step 5.2: Написать failing-тест на HMAC**

В тот же файл:

```python
def test_verify_unisender_signature_match() -> None:
    import hashlib
    import hmac as _hmac
    from backend.api.webhooks import _verify_unisender_signature

    body = b'{"events_by_user":[]}'
    secret = "test_secret_abc"
    sig = _hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert _verify_unisender_signature(body, sig, secret) is True


def test_verify_unisender_signature_mismatch() -> None:
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", "wrong_sig", "secret") is False


def test_verify_unisender_signature_empty_header() -> None:
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", None, "secret") is False
    assert _verify_unisender_signature(b"body", "", "secret") is False


def test_verify_unisender_signature_no_secret() -> None:
    """Без секрета — всегда False (запрещаем работу webhook'а без HMAC-секрета)."""
    from backend.api.webhooks import _verify_unisender_signature
    assert _verify_unisender_signature(b"body", "anysig", None) is False
    assert _verify_unisender_signature(b"body", "anysig", "") is False
```

- [ ] **Step 5.3: Запустить — должны fail**

Run: `pytest tests/test_unisender_webhook_parsing.py -v`
Expected: FAIL — ImportError на `_parse_unisender_batch` и `_verify_unisender_signature`.

- [ ] **Step 5.4: Реализовать helper'ы в `backend/api/webhooks.py`**

> **Update Task 6 fix-up commit:** `_UNISENDER_EVENT_TYPES`, `_parse_unisender_batch` и секция-заголовок `# === UniSender Go webhook (Sprint 12) ===` были удалены как мёртвый код. Вариант C не использует `_parse_unisender_batch` — он работает через `_map_unisender_to_event_type` и `_make_email_event_id` внутри существующего endpoint'а. Тестовый файл `tests/test_unisender_webhook_parsing.py` (5 тестов) также удалён в том же fix-up коммите.

В конец файла (после существующих хелперов):

```python
# ====================== UniSender Go webhook (Sprint 12) ======================

# Маппинг event_name из UniSender → допустимые значения нашего CHECK'а.
# Если UniSender пришлёт что-то новое — пропускаем (не валим webhook).
_UNISENDER_EVENT_TYPES = {
    "delivered",
    "opened",
    "clicked",
    "bounced",
    "unsubscribed",
    "spam_complaint",
    "soft_bounced",
    "hard_bounced",
}


def _verify_unisender_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str | None,
) -> bool:
    """HMAC-SHA256 от raw-body с UNISENDER_WEBHOOK_SECRET.

    Returns False (а не raise), чтобы caller сам решил статус-код.
    Сравнение через compare_digest — против тайминг-атак.
    """
    if not secret:
        return False
    if not signature_header:
        return False
    expected = hmac.new(
        secret.encode("utf-8"),
        raw_body,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def _parse_unisender_batch(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Извлекает плоский список нормализованных событий из batch'а UniSender Go.

    Пропускает:
      - события без metadata.inn (orphan — не наши отправки);
      - события с неизвестным event_name (за пределами _UNISENDER_EVENT_TYPES).

    Returns:
        Список dict'ов с полями event_id, inn, event_type, provider_message_id,
        event_at (datetime aware), payload (исходный event_data).
    """
    out: list[dict[str, Any]] = []
    for user_block in payload.get("events_by_user", []) or []:
        for ev in user_block.get("events", []) or []:
            event_id = ev.get("event_id")
            event_name = ev.get("event_name")
            event_data = ev.get("event_data") or {}
            metadata = event_data.get("metadata") or {}
            inn = metadata.get("inn")

            if not event_id or not event_name or not inn:
                logger.warning(
                    "unisender_webhook: orphan event "
                    "(event_id={!r}, event_name={!r}, inn={!r})",
                    event_id, event_name, inn,
                )
                continue
            if event_name not in _UNISENDER_EVENT_TYPES:
                logger.warning(
                    "unisender_webhook: unknown event_name={!r} event_id={!r}",
                    event_name, event_id,
                )
                continue

            delivery_info = event_data.get("delivery_info") or {}
            ts = delivery_info.get("delivery_subevent_timestamp")
            event_at = (
                datetime.fromtimestamp(ts, tz=timezone.utc)
                if isinstance(ts, (int, float))
                else datetime.now(timezone.utc)
            )

            out.append({
                "event_id": str(event_id),
                "inn": str(inn),
                "event_type": event_name,
                "provider_message_id": event_data.get("job_id"),
                "event_at": event_at,
                "payload": event_data,
            })
    return out
```

- [ ] **Step 5.5: Запустить — должны pass**

Run: `pytest tests/test_unisender_webhook_parsing.py -v`
Expected: PASS (9 passed).

- [ ] **Step 5.6: Commit**

```bash
git add backend/api/webhooks.py tests/test_unisender_webhook_parsing.py
git commit -m "feat(webhook): UniSender HMAC + parser (pure functions)"
```

---

## Task 6: Расширить существующий endpoint `POST /webhooks/unisender` (запись в email_events)

> **REWRITTEN 2026-05-25:** Изначально Task 6 создавал новый endpoint `/webhooks/unisender-event` с HMAC. Обнаружено, что Sprint 4 уже имеет `/webhooks/unisender` с X-Auth-Token авторизацией + delivery_events в enrichment + stage-логикой на bounce/spam/click. Выбран вариант C: **расширяем существующий endpoint**, добавляя параллельную запись в `email_events`. Новых URL'ов и HMAC нет.

**Files:**
- Modify: `backend/api/webhooks.py` — в существующий `unisender_webhook` добавить INSERT в email_events
- Create: `tests/test_unisender_webhook_endpoint.py`

**Что менять в существующем endpoint'е:**

Внутри цикла `for event in events:` после строки `delivery_events.append(evt_record)` (примерно строка 389) ДОБАВИТЬ параллельную запись в `email_events`. Существующая логика записи в `enrichment.delivery_events` ОСТАЁТСЯ — это lead-side история, и она ценная для аналитики. Новая таблица `email_events` — это funnel-side источник истины для Re-engagement Agent.

Существующая X-Auth-Token авторизация (строки 304-321) — НЕ ТРОГАТЬ.
Существующий stage demote (BOUNCE_EVENTS/SPAM/UNSUB/CLICK) — НЕ ТРОГАТЬ.
Существующий dedup по `delivery_events` — НЕ ТРОГАТЬ (он защищает от дубль-вставок в lead.enrichment; для email_events дедуп на уровне PK).

**Маппинг event_name → email_events.event_type:**

Sprint 4 endpoint использует имена событий из UniSender Go (`event_name`: `hard_bounce`, `spam`, `complained`, `clicked`, `opened`, `delivered`, `unsubscribed`, `sent`).
`_UNISENDER_EVENT_TYPES` (Task 5) ожидает: `delivered/opened/clicked/bounced/unsubscribed/spam_complaint/soft_bounced/hard_bounced`.

Маппинг (в новом helper'е `_map_unisender_to_event_type`):
- `hard_bounce` / `hard_bounced` → `hard_bounced`
- `soft_bounce` / `soft_bounced` → `soft_bounced`
- `spam` / `complained` → `spam_complaint`
- `unsubscribed` → `unsubscribed`
- `opened` → `opened`
- `clicked` → `clicked`
- `delivered` → `delivered`
- `sent` (от UniSender — accepted by MTA) → пропускаем (это не наш sent в смысле бизнеса)
- что-то ещё → пропускаем, лог warning

**Извлечение event_id для email_events.PK:**

UniSender Go отдаёт `event_id` внутри события (см. формат в Task 5). Существующий endpoint его не использует. Достаём его как `event.get("event_id")`. Если отсутствует — конструируем суррогатный из `(inn, provider_job_id, event_name, timestamp)` хешем sha256 (первые 16 байт hex). Это нужно, чтобы дедупликация работала и для legacy-событий без event_id.

- [ ] **Step 6.1: Написать failing-тесты на endpoint**

`tests/test_unisender_webhook_endpoint.py`:

```python
"""Существующий /webhooks/unisender теперь пишет в email_events.

Эти тесты проверяют только новый поведенческий слой (запись в email_events
+ маппинг event_name). Существующая авторизация X-Auth-Token и stage-логика
из Sprint 4 покрываются отдельным test-suite — мы не дублируем.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from backend.api.leads import get_db
from backend.core.settings import settings
from backend.db.models import Base, EmailEvent, Lead, LeadStage
from backend.main import app


TOKEN = "test_unisender_token_abc123"


@pytest.fixture()
def db_session_factory():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    with SessionLocal() as s:
        s.add_all([
            Lead(inn="1111111111", name="Жив-ООО", stage=LeadStage.SENT,
                 email="alive@example.ru"),
            Lead(inn="2222222222", name="Горячий", stage=LeadStage.REPLIED_HOT,
                 email="hot@example.ru"),
        ])
        s.commit()
    yield SessionLocal


@pytest.fixture()
def client(db_session_factory, monkeypatch) -> TestClient:
    monkeypatch.setattr(settings, "unisender_webhook_secret", TOKEN)

    def _get_db():
        with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _build_payload(event_id: str | None, event_name: str, inn: str) -> dict:
    """UniSender Go batch формат. event_id может быть None для legacy-событий."""
    ev: dict = {
        "event_name": event_name,
        "event_data": {
            "metadata": {"inn": inn, "lead_name": "Тест"},
            "job_id": "job_xyz",
            "email": "test@example.ru",
            "delivery_info": {
                "delivery_subevent_timestamp": int(
                    datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc).timestamp()
                ),
            },
        },
    }
    if event_id is not None:
        ev["event_id"] = event_id
    return {"events_by_user": [{"events": [ev]}]}


def _headers() -> dict:
    return {"X-Auth-Token": TOKEN, "Content-Type": "application/json"}


def test_opened_event_inserts_to_email_events(client, db_session_factory) -> None:
    payload = _build_payload("e_001", "opened", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_001")
        assert row is not None
        assert row.event_type == "opened"
        assert row.inn == "1111111111"


def test_duplicate_event_id_no_second_insert(client, db_session_factory) -> None:
    payload = _build_payload("e_002", "opened", "1111111111")
    body = json.dumps(payload).encode()
    r1 = client.post("/webhooks/unisender", content=body, headers=_headers())
    r2 = client.post("/webhooks/unisender", content=body, headers=_headers())
    assert r1.status_code == 200 and r2.status_code == 200

    with db_session_factory() as s:
        rows = s.scalars(select(EmailEvent).where(EmailEvent.event_id == "e_002")).all()
        assert len(rows) == 1


def test_hard_bounce_maps_to_hard_bounced_event_type(client, db_session_factory) -> None:
    """UniSender Sprint-4-style имя `hard_bounce` → email_events.event_type='hard_bounced'."""
    payload = _build_payload("e_003", "hard_bounce", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_003")
        assert row is not None
        assert row.event_type == "hard_bounced"


def test_spam_maps_to_spam_complaint(client, db_session_factory) -> None:
    payload = _build_payload("e_004", "spam", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        row = s.get(EmailEvent, "e_004")
        assert row is not None
        assert row.event_type == "spam_complaint"


def test_event_without_event_id_falls_back_to_surrogate(client, db_session_factory) -> None:
    """Legacy-событие без event_id всё равно пишется (суррогат на основе ИНН+job_id+name+ts)."""
    payload = _build_payload(None, "opened", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        rows = s.scalars(select(EmailEvent).where(EmailEvent.inn == "1111111111")).all()
        assert len(rows) == 1
        assert rows[0].event_id  # суррогатный, но не пустой


def test_unknown_event_name_skips_email_events(client, db_session_factory) -> None:
    """Сегодня UniSender может добавить что-то новое (например 'queued') — email_events его не примет."""
    payload = _build_payload("e_005", "queued", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    # Endpoint всё равно 200 (старая логика не валит). Но в email_events ничего нет.
    assert resp.status_code == 200

    with db_session_factory() as s:
        assert s.get(EmailEvent, "e_005") is None


def test_existing_x_auth_token_rejected_if_wrong(client, db_session_factory) -> None:
    """Регрессионный тест: существующая X-Auth-Token защита продолжает работать."""
    payload = _build_payload("e_006", "opened", "1111111111")
    resp = client.post(
        "/webhooks/unisender",
        content=json.dumps(payload).encode(),
        headers={"X-Auth-Token": "wrong", "Content-Type": "application/json"},
    )
    assert resp.status_code == 401

    with db_session_factory() as s:
        assert s.get(EmailEvent, "e_006") is None  # ничего не записано


def test_existing_stage_demote_still_works(client, db_session_factory) -> None:
    """Регрессионный тест: hard_bounce для лида в SENT всё ещё переводит в LOST.

    (Это поведение Sprint 4 — не должно сломаться от нашего добавления.)
    """
    payload = _build_payload("e_007", "hard_bounce", "1111111111")
    resp = client.post("/webhooks/unisender", content=json.dumps(payload).encode(), headers=_headers())
    assert resp.status_code == 200

    with db_session_factory() as s:
        lead = s.get(Lead, "1111111111")
        assert lead.stage == LeadStage.LOST
```

- [ ] **Step 6.2: Запустить — должны fail**

Run: `.venv/bin/pytest tests/test_unisender_webhook_endpoint.py -v`
Expected: FAIL — `email_events` записи нет (некоторые тесты), либо `event_name=hard_bounce` → `event_type=hard_bounce` вместо `hard_bounced` (неверный маппинг).

Конкретно: первый тест (`test_opened_event_inserts_to_email_events`) упадёт с `AssertionError: row is None` — мы ещё не вставляем в email_events.

- [ ] **Step 6.3: Реализовать маппинг и вставку в email_events**

Открыть `backend/api/webhooks.py`. Найти существующий endpoint `unisender_webhook` (строка ~291). Не трогать его внешний контракт. Внутри цикла `for event in events:`, после `delivery_events.append(evt_record)` (~строка 389), добавить новый блок.

**Сначала** — добавить наверху файла helper `_map_unisender_to_event_type` рядом с уже существующим `_parse_unisender_batch` (после него, перед `# UniSender Go webhook (Sprint 12)` или внутри той же секции):

```python
# Маппинг event_name из Sprint 4 endpoint'а → допустимые значения CHECK'а
# в email_events. UniSender Go исторически слал короткие имена (hard_bounce,
# spam), но в нашей таблице мы храним нормализованные (hard_bounced,
# spam_complaint), совпадающие с CHECK constraint в миграции.
_UNISENDER_EVENT_NAME_MAP = {
    "hard_bounce": "hard_bounced",
    "hard_bounced": "hard_bounced",
    "soft_bounce": "soft_bounced",
    "soft_bounced": "soft_bounced",
    "spam": "spam_complaint",
    "complained": "spam_complaint",
    "spam_complaint": "spam_complaint",
    "unsubscribed": "unsubscribed",
    "opened": "opened",
    "clicked": "clicked",
    "delivered": "delivered",
    # "sent" из UniSender Sprint 4 = "accepted by MTA" — это не наша
    # стадия SENT (отправка). Пропускаем, не пишем в email_events.
}


def _map_unisender_to_event_type(event_name: str) -> str | None:
    """Нормализует UniSender event_name → email_events.event_type или None.

    None означает «не пишем» (например, "sent" / "queued" / unknown).
    """
    return _UNISENDER_EVENT_NAME_MAP.get((event_name or "").lower())


def _make_email_event_id(
    explicit: str | None,
    inn: str,
    provider_job_id: str | None,
    event_name: str,
    event_at: datetime,
) -> str:
    """event_id для email_events.

    UniSender Go отдаёт event_id, но для совместимости с легси-payload'ами
    (где event_id мог быть пропущен) делаем суррогатный sha256-первые-16-hex
    от (inn, job_id, event_name, timestamp). Стабильный для одинаковых
    событий → дедуп через PK всё равно работает.
    """
    if explicit:
        return str(explicit)
    seed = f"{inn}:{provider_job_id or ''}:{event_name}:{int(event_at.timestamp())}".encode()
    return hashlib.sha256(seed).hexdigest()[:32]
```

`hashlib` уже импортирован в webhooks.py.

**Затем** — внутри существующего `for event in events:` цикла, СРАЗУ ПОСЛЕ `delivery_events.append(evt_record)` (примерно строка 389-390), добавить:

```python
        # === Sprint 12: параллельная запись в email_events ===
        # Source of truth для Re-engagement Agent. lead.enrichment.delivery_events
        # остаётся для lead-side аналитики; email_events — для funnel-level
        # queries (opened без клика, bounce-rate по нише и т.п.).
        normalized = _map_unisender_to_event_type(event_name)
        if normalized:
            event_at_dt = datetime.now(timezone.utc)
            ts = event_data.get("delivery_info", {}).get("delivery_subevent_timestamp")
            if isinstance(ts, (int, float)):
                event_at_dt = datetime.fromtimestamp(ts, tz=timezone.utc)

            event_id = _make_email_event_id(
                event.get("event_id"),
                inn,
                evt_record["provider_job_id"],
                event_name,
                event_at_dt,
            )

            new_email_event = EmailEvent(
                event_id=event_id,
                inn=inn,
                provider_message_id=evt_record["provider_job_id"],
                event_type=normalized,
                event_at=event_at_dt,
                payload=event_data,
            )
            try:
                db.add(new_email_event)
                db.flush()  # forces INSERT, ловим конфликт сразу
            except IntegrityError:
                db.rollback()
                logger.debug(
                    "email_events: дубль event_id={} (pre-existing)", event_id
                )
                # Откат не отменяет ранее накопленные изменения lead.enrichment,
                # но текущая UPDATE Lead ниже в цикле прокатывается отдельным
                # db.execute(update(...)).commit() — так что rollback() здесь
                # безопасен. Главное — не плодим дубли в email_events.
        else:
            logger.debug(
                "email_events: event_name={!r} не маппится → пропускаем", event_name
            )
        # === конец Sprint 12 блока ===
```

**Импорт `EmailEvent`** — добавить в существующий импорт `from backend.db.models import ...` в начале файла.

**Импорт `IntegrityError`** — добавить `from sqlalchemy.exc import IntegrityError` (проверь, нет ли уже).

- [ ] **Step 6.4: Запустить тесты endpoint'а**

```
.venv/bin/pytest tests/test_unisender_webhook_endpoint.py -v
```
Expected: 8 passed.

Возможные подводные камни:
- Существующий код после `delivery_events.append(...)` делает `db.execute(update(Lead)...)` и `db.commit()`. Наш `db.add(new_email_event); db.flush()` встраивается перед этим update — если flush падает с IntegrityError на дубль, `db.rollback()` откатывает только текущую транзакцию sessions. Существующая логика update'а тоже в рамках той же transaction, так что нужно убедиться что после rollback'а update Lead всё ещё работает.

Если вылезут краевые случаи — STOP и report BLOCKED. Не пытайся самостоятельно решать race-conditions с транзакциями.

- [ ] **Step 6.5: Прогнать ВСЕ тесты — ничего не сломали**

```
.venv/bin/pytest -q
```
Expected: всё зелёное, новый счёт = предыдущий 87 + 8 = 95.

- [ ] **Step 6.6: Commit**

```bash
git add backend/api/webhooks.py tests/test_unisender_webhook_endpoint.py
git commit -m "feat(webhook): /webhooks/unisender пишет в email_events (Sprint 12, вариант C)"
```

Импорты сверху файла дополнить (если их нет):

```python
from sqlalchemy.exc import IntegrityError

from backend.db.models import EmailEvent
```

- [ ] **Step 6.4: Запустить тесты endpoint'а**

Run: `pytest tests/test_unisender_webhook_endpoint.py -v`
Expected: PASS (6 passed).

- [ ] **Step 6.5: Прогнать ВСЕ тесты — ничего не сломали**

Run: `pytest -q`
Expected: всё зелёное, ноль регрессий.

- [ ] **Step 6.6: Commit**

```bash
git add backend/api/webhooks.py tests/test_unisender_webhook_endpoint.py
git commit -m "feat(webhook): POST /webhooks/unisender-event — HMAC + events log + bounce demote"
```

---

## Task 7: `safe_send_email` — добавить флаг `is_reengagement`

**Files:**
- Modify: `backend/services/outreach_sender.py`

- [ ] **Step 7.1: Расширить сигнатуру**

В `backend/services/outreach_sender.py`, в `def safe_send_email`:

Найти текущую сигнатуру (`backend/services/outreach_sender.py:44-55`) и добавить параметр **последним** (чтобы не сломать существующие keyword-only вызовы):

```python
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
    is_reengagement: bool = False,    # ← НОВОЕ
) -> OutreachAttempt:
```

В docstring перед `Returns:` добавить:

```
        is_reengagement: True для дожимающего письма (Sprint 12). Помечает
            запись в outreach_attempts для аналитики. Идемпотентность всё
            равно через tx_id — этот флаг только для отчётности.
```

Найти место создания `OutreachAttempt(...)` (строка около 84-92) и добавить поле:

```python
    new_attempt = OutreachAttempt(
        lead_inn=lead_inn,
        tx_id=tx_id,
        channel="email_unisender",
        template_version=template_version,
        status="pending",
        recipient_email=recipient_email,
        subject=subject,
        is_reengagement=is_reengagement,   # ← НОВОЕ
    )
```

- [ ] **Step 7.2: Прогнать все тесты — существующие вызовы не сломаны**

Run: `pytest -q`
Expected: всё зелёное. Default `False` гарантирует backward-compat.

- [ ] **Step 7.3: Commit**

```bash
git add backend/services/outreach_sender.py
git commit -m "feat(safe-send): добавить is_reengagement=False — Sprint 12 hook"
```

---

## Task 8: `_classify_trigger` (телеметрия)

**Files:**
- Modify: `backend/agents/re_engagement/runner.py` (создать) — пока только эта функция
- Create: `tests/test_reengage_classify_trigger.py`

- [ ] **Step 8.1: Написать failing-тесты**

`tests/test_reengage_classify_trigger.py`:

```python
"""_classify_trigger — приоритет clicked > opened > no_event."""
from __future__ import annotations

from datetime import datetime, timezone

from backend.agents.re_engagement.runner import _classify_trigger


def _ev(event_type: str) -> dict:
    return {"event_type": event_type, "event_at": datetime.now(timezone.utc)}


def test_no_events_returns_no_event() -> None:
    assert _classify_trigger([]) == "no_event"


def test_only_opened_returns_opened() -> None:
    assert _classify_trigger([_ev("opened")]) == "opened"


def test_only_clicked_returns_clicked() -> None:
    assert _classify_trigger([_ev("clicked")]) == "clicked"


def test_opened_and_clicked_returns_clicked() -> None:
    """Приоритет clicked > opened."""
    assert _classify_trigger([_ev("opened"), _ev("clicked")]) == "clicked"


def test_delivered_only_returns_no_event() -> None:
    """delivered ≠ интерес. opened/clicked — да, delivered — нет."""
    assert _classify_trigger([_ev("delivered")]) == "no_event"


def test_ignores_bounces_and_unsubscribed() -> None:
    """Эти лиды отсечены SQL-фильтром раньше, но _classify должен быть устойчив."""
    assert _classify_trigger([_ev("bounced"), _ev("unsubscribed")]) == "no_event"
```

- [ ] **Step 8.2: Запустить — должны fail (import error)**

Run: `pytest tests/test_reengage_classify_trigger.py -v`
Expected: FAIL — `ImportError` на `_classify_trigger`.

- [ ] **Step 8.3: Реализовать `runner.py` (заглушка с одной функцией)**

`backend/agents/re_engagement/runner.py`:

```python
"""Re-engagement cron-agent — Sprint 12.

Раз в час: SELECT кандидатов в окне 48-72ч → render_followup →
safe_send_email → пометка enrichment.reengagement_log.

Запуск:
    python -m backend.agents.re_engagement.runner             # один тик
    python -m backend.agents.re_engagement.runner --dry-run   # без отправки

См. docs/superpowers/specs/2026-05-25-re-engagement-agent-design.md.
"""
from __future__ import annotations

from typing import Iterable, Literal

# Допустимые значения trigger_event, которые мы кладём в
# enrichment.reengagement_log.trigger_event для последующей аналитики.
TriggerEvent = Literal["opened", "clicked", "no_event"]


def _classify_trigger(events: Iterable[dict]) -> TriggerEvent:
    """Возвращает trigger_event для записи в reengagement_log.

    ЭТА ФУНКЦИЯ НЕ ВЛИЯЕТ НА РЕШЕНИЕ "ДОЖИМАТЬ ИЛИ НЕТ" — это решает
    SQL-фильтр в _select_candidates. _classify_trigger используется
    только для телеметрии.

    Приоритет: clicked > opened > no_event. delivered/bounced/etc игнорим.
    """
    seen_opened = False
    for ev in events:
        if ev.get("event_type") == "clicked":
            return "clicked"
        if ev.get("event_type") == "opened":
            seen_opened = True
    return "opened" if seen_opened else "no_event"
```

- [ ] **Step 8.4: Запустить — должны pass**

Run: `pytest tests/test_reengage_classify_trigger.py -v`
Expected: PASS (6 passed).

- [ ] **Step 8.5: Commit**

```bash
git add backend/agents/re_engagement/runner.py tests/test_reengage_classify_trigger.py
git commit -m "feat(reengage): _classify_trigger — clicked > opened > no_event"
```

---

## Task 9: SQL-фильтр кандидатов (`_select_candidates`)

**Files:**
- Modify: `backend/agents/re_engagement/runner.py`
- Create: `tests/test_reengage_runner_query.py`

- [ ] **Step 9.1: Написать failing-тесты**

`tests/test_reengage_runner_query.py`:

```python
"""SQL-фильтр кандидатов на дожим. SQLite-фикстура (семантика совпадает)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from backend.agents.re_engagement.runner import _select_candidates
from backend.db.models import (
    Base, EmailEvent, Lead, LeadStage, OutreachAttempt
)


NOW = datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc)


def _hours_ago(n: int) -> datetime:
    return NOW - timedelta(hours=n)


@pytest.fixture()
def db() -> Session:
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _seed_lead(
    db: Session, inn: str, stage: LeadStage, sent_hours_ago: int | None = None,
    enrichment: dict | None = None,
) -> None:
    db.add(Lead(
        inn=inn, name=f"Lead {inn}", stage=stage,
        email=f"{inn}@example.ru",
        enrichment=enrichment or {},
    ))
    if sent_hours_ago is not None:
        db.add(OutreachAttempt(
            lead_inn=inn,
            tx_id=f"{inn}:v9.6:test",
            channel="email_unisender",
            template_version="v9.6",
            status="sent",
            is_reengagement=False,
            recipient_email=f"{inn}@example.ru",
            subject="Тема",
            sent_at=_hours_ago(sent_hours_ago),
        ))
    db.commit()


def test_sent_50h_ago_is_candidate(db: Session) -> None:
    _seed_lead(db, "1000000001", LeadStage.SENT, sent_hours_ago=50)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000001"]


def test_sent_30h_ago_too_early(db: Session) -> None:
    _seed_lead(db, "1000000002", LeadStage.SENT, sent_hours_ago=30)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_sent_80h_ago_too_late(db: Session) -> None:
    """Окно ≤ 72ч — что выпало, забыли (иначе спам через месяц)."""
    _seed_lead(db, "1000000003", LeadStage.SENT, sent_hours_ago=80)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_already_reengaged_skipped(db: Session) -> None:
    _seed_lead(
        db, "1000000004", LeadStage.SENT, sent_hours_ago=60,
        enrichment={"reengagement_log": {"sent_at": "...", "version": "v1"}},
    )
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_replied_hot_skipped(db: Session) -> None:
    _seed_lead(db, "1000000005", LeadStage.REPLIED_HOT, sent_hours_ago=60)
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_meeting_requested_60h_is_candidate(db: Session) -> None:
    """Sprint 9 backlog риск 1 — клиент попросил встречу, потом замолчал."""
    _seed_lead(db, "1000000006", LeadStage.MEETING_REQUESTED, sent_hours_ago=60)
    candidates = _select_candidates(db, now=NOW, limit=50)
    assert [l.inn for l in candidates] == ["1000000006"]


def test_hard_bounced_skipped(db: Session) -> None:
    _seed_lead(db, "1000000007", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_bounce",
        inn="1000000007",
        event_type="hard_bounced",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_spam_complaint_skipped(db: Session) -> None:
    _seed_lead(db, "1000000008", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_spam",
        inn="1000000008",
        event_type="spam_complaint",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_unsubscribed_skipped(db: Session) -> None:
    _seed_lead(db, "1000000009", LeadStage.SENT, sent_hours_ago=60)
    db.add(EmailEvent(
        event_id="evt_unsub",
        inn="1000000009",
        event_type="unsubscribed",
        event_at=_hours_ago(55),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_no_email_skipped(db: Session) -> None:
    db.add(Lead(
        inn="1000000010", name="No email", stage=LeadStage.SENT,
        email=None, enrichment={},
    ))
    db.add(OutreachAttempt(
        lead_inn="1000000010", tx_id="1000000010:v9.6:x",
        channel="email_unisender", template_version="v9.6", status="sent",
        is_reengagement=False, sent_at=_hours_ago(60),
    ))
    db.commit()
    assert _select_candidates(db, now=NOW, limit=50) == []


def test_limit_caps_results(db: Session) -> None:
    for i in range(5):
        _seed_lead(db, f"100000020{i}", LeadStage.SENT, sent_hours_ago=50 + i)
    candidates = _select_candidates(db, now=NOW, limit=3)
    assert len(candidates) == 3


def test_order_by_oldest_first(db: Session) -> None:
    """ORDER BY sent_at ASC — старые в окне идут первыми (FIFO)."""
    _seed_lead(db, "1000000031", LeadStage.SENT, sent_hours_ago=50)
    _seed_lead(db, "1000000032", LeadStage.SENT, sent_hours_ago=70)
    _seed_lead(db, "1000000033", LeadStage.SENT, sent_hours_ago=60)
    candidates = _select_candidates(db, now=NOW, limit=10)
    assert [l.inn for l in candidates] == ["1000000032", "1000000033", "1000000031"]
```

- [ ] **Step 9.2: Запустить — должны fail**

Run: `pytest tests/test_reengage_runner_query.py -v`
Expected: FAIL — `ImportError` на `_select_candidates`.

- [ ] **Step 9.3: Реализовать `_select_candidates`**

Добавить в `backend/agents/re_engagement/runner.py`:

```python
from datetime import datetime, timedelta, timezone
from typing import List

from sqlalchemy import and_, exists, func, not_, or_, select
from sqlalchemy.orm import Session, aliased

from backend.db.models import EmailEvent, Lead, LeadStage, OutreachAttempt


# Стадии, которых дожимаем. Вариант B из спеки — OPENED/CLICKED НЕ в enum,
# поэтому здесь только SENT (после первой отправки, никакого взаимодействия)
# и MEETING_REQUESTED (Sprint 9 backlog риск 1 — клиент попросил, замолчал).
_REENGAGE_STAGES = (LeadStage.SENT, LeadStage.MEETING_REQUESTED)

# События, наличие которых отсекает лида от дожима.
_DEAD_EVENTS = ("hard_bounced", "spam_complaint", "unsubscribed")


def _select_candidates(
    db: Session,
    *,
    now: datetime,
    limit: int,
) -> List[Lead]:
    """SELECT лидов для дожима в окне 48-72ч.

    Окно `BETWEEN now-72h AND now-48h`:
      - cron бежит раз в час → лид с sent_at=50h попадёт через час после
        нижней границы;
      - верхняя граница не даёт «оживить» лида с sent_at=30 дней назад
        (если cron долго не работал), что выглядело бы как спам.

    Дополнительные фильтры:
      - stage IN (sent, meeting_requested) — вариант B из спеки;
      - email IS NOT NULL — слать нечего без адреса;
      - НЕ дожимали раньше (enrichment не содержит reengagement_log);
      - НЕТ ни одного hard_bounced/spam_complaint/unsubscribed события.

    ORDER BY sent_at ASC — FIFO в окне (старые в окне идут первыми).
    """
    upper = now - timedelta(hours=48)
    lower = now - timedelta(hours=72)

    # Подзапрос: последняя `sent`-попытка для каждого лида (не reengagement),
    # её sent_at должна попасть в окно.
    oa = OutreachAttempt
    last_sent_subq = (
        select(oa.lead_inn, func.max(oa.sent_at).label("last_sent_at"))
        .where(oa.status == "sent", oa.is_reengagement.is_(False))
        .group_by(oa.lead_inn)
        .subquery()
    )

    # Существование любого «мёртвого» события у этого лида.
    dead_event_exists = (
        select(EmailEvent.event_id)
        .where(EmailEvent.inn == Lead.inn, EmailEvent.event_type.in_(_DEAD_EVENTS))
        .exists()
    )

    # JSONB ? 'reengagement_log' на Postgres; на SQLite (тесты) фоллбек —
    # json_extract is not null. SQLAlchemy сам подберёт оператор через
    # has_key для JSONB; для портативности тестов сравниваем через
    # CAST + LIKE (см. ниже).
    # Простое решение: в Postgres — has_key, в SQLite — json_extract.
    enrichment_col = Lead.enrichment

    # Универсальный подход: проверяем что в enrichment нет ключа reengagement_log.
    # На JSONB используем оператор `?`, на JSON в SQLite — функцию json_extract.
    dialect_name = db.bind.dialect.name if db.bind else ""
    if dialect_name == "postgresql":
        no_reengagement = not_(enrichment_col.has_key("reengagement_log"))  # noqa: W601
    else:
        no_reengagement = func.json_extract(
            func.cast(enrichment_col, type_=None), "$.reengagement_log"
        ).is_(None)

    stmt = (
        select(Lead)
        .join(last_sent_subq, last_sent_subq.c.lead_inn == Lead.inn)
        .where(
            Lead.stage.in_(_REENGAGE_STAGES),
            Lead.email.is_not(None),
            last_sent_subq.c.last_sent_at >= lower,
            last_sent_subq.c.last_sent_at <= upper,
            no_reengagement,
            not_(dead_event_exists),
        )
        .order_by(last_sent_subq.c.last_sent_at.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt).all())
```

**Важно про портативность:** для тестов на sqlite используется `json_extract`, в проде — Postgres-оператор `?` через `enrichment.has_key(...)`. Это единственное место с диалект-зависимой логикой; зафиксировано комментарием.

- [ ] **Step 9.4: Запустить — должны pass**

Run: `pytest tests/test_reengage_runner_query.py -v`
Expected: PASS (12 passed).

- [ ] **Step 9.5: Прогнать ВСЕ тесты**

Run: `pytest -q`
Expected: всё зелёное.

- [ ] **Step 9.6: Commit**

```bash
git add backend/agents/re_engagement/runner.py tests/test_reengage_runner_query.py
git commit -m "feat(reengage): _select_candidates — 48-72ч окно, отсев мёртвых"
```

---

## Task 10: Главная функция `run_once` + CLI entrypoint

**Files:**
- Modify: `backend/agents/re_engagement/runner.py`

- [ ] **Step 10.1: Реализовать `run_once`**

Добавить в `backend/agents/re_engagement/runner.py`:

```python
import argparse
import sys
from pathlib import Path

from loguru import logger
from sqlalchemy import select, update
from sqlalchemy.orm.attributes import flag_modified

from backend.agents.re_engagement.templates import (
    REENGAGEMENT_VERSION, render_followup
)
from backend.core.settings import settings
from backend.db.session import SessionLocal
from backend.services.outreach_sender import safe_send_email


HEARTBEAT_PATH = "/tmp/reengage_alive"


def _events_for(db: Session, inn: str) -> list[dict]:
    """Все события для лида в формате [{event_type, event_at}, ...]."""
    rows = db.scalars(
        select(EmailEvent).where(EmailEvent.inn == inn)
    ).all()
    return [{"event_type": r.event_type, "event_at": r.event_at} for r in rows]


def _last_sent_subject(db: Session, inn: str) -> str:
    """Subject последнего успешного `sent`-attempt'а (не reengagement)."""
    row = db.scalar(
        select(OutreachAttempt)
        .where(
            OutreachAttempt.lead_inn == inn,
            OutreachAttempt.status == "sent",
            OutreachAttempt.is_reengagement.is_(False),
        )
        .order_by(OutreachAttempt.sent_at.desc())
        .limit(1)
    )
    return (row.subject if row and row.subject else "") or ""


def run_once(*, dry_run: bool = False) -> dict:
    """Один тик cron'а. Возвращает счётчики для лога/тестов."""
    if not settings.reengagement_enabled and not dry_run:
        logger.info("reengage: REENGAGEMENT_ENABLED=false → выход без действий")
        return {"enabled": False, "sent": 0, "skipped": 0}

    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        candidates = _select_candidates(
            db, now=now, limit=settings.reengagement_hourly_limit
        )
        logger.info("reengage: запуск (dry_run={}), кандидатов={}", dry_run, len(candidates))

        sent_count = 0
        skipped_count = 0

        for lead in candidates:
            trigger = _classify_trigger(_events_for(db, lead.inn))
            subject, body = render_followup(lead, _last_sent_subject(db, lead.inn))

            if dry_run:
                logger.info(
                    "reengage[dry]: lead={} trigger={} subject={!r}",
                    lead.inn, trigger, subject,
                )
                skipped_count += 1
                continue

            tx_id = f"{lead.inn}:{REENGAGEMENT_VERSION}:reengage"
            result = safe_send_email(
                db=db,
                lead_inn=lead.inn,
                tx_id=tx_id,
                subject=subject,
                body=body,
                recipient_email=lead.email,
                recipient_name=lead.name,
                fio_director=lead.fio_director,
                template_version=REENGAGEMENT_VERSION,
                is_reengagement=True,
            )

            if result.status != "sent":
                logger.warning(
                    "reengage: lead={} → пропуск, status={} err={!r}",
                    lead.inn, result.status, result.error,
                )
                skipped_count += 1
                continue

            # Помечаем enrichment.reengagement_log — главный источник
            # идемпотентности (помимо tx_id в outreach_attempts).
            log_entry = {
                "sent_at": now.isoformat(),
                "version": REENGAGEMENT_VERSION,
                "provider_message_id": result.provider_job_id,
                "trigger_event": trigger,
            }
            # SQLAlchemy не видит мутации dict без flag_modified
            lead.enrichment = dict(lead.enrichment or {})
            lead.enrichment["reengagement_log"] = log_entry
            flag_modified(lead, "enrichment")
            db.commit()

            sent_count += 1
            logger.info(
                "reengage: lead={} trigger={} → отправлено job_id={}",
                lead.inn, trigger, result.provider_job_id,
            )

    # Heartbeat
    try:
        Path(HEARTBEAT_PATH).touch()
    except OSError as exc:
        logger.warning("reengage: heartbeat write failed: {!r}", exc)

    logger.info("reengage: завершён sent={} skipped={}", sent_count, skipped_count)
    return {"enabled": True, "sent": sent_count, "skipped": skipped_count}


def _main() -> int:
    parser = argparse.ArgumentParser(description="Re-engagement Agent — Sprint 12")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Печатает кандидатов и subject без отправки. Игнорирует REENGAGEMENT_ENABLED.",
    )
    args = parser.parse_args()
    run_once(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
```

- [ ] **Step 10.2: Smoke-проверка — модуль импортируется и `--help` работает**

Run: `python -m backend.agents.re_engagement.runner --help`
Expected: вывод argparse-хелпа с флагом `--dry-run`.

- [ ] **Step 10.3: Прогнать все тесты**

Run: `pytest -q`
Expected: всё зелёное.

- [ ] **Step 10.4: Commit**

```bash
git add backend/agents/re_engagement/runner.py
git commit -m "feat(reengage): run_once + CLI с --dry-run + heartbeat"
```

---

## Task 11: Cron-файл

**Files:**
- Create: `deploy/cron.d/ai-sdr-reengage`

- [ ] **Step 11.1: Создать cron-файл**

`deploy/cron.d/ai-sdr-reengage`:

```
# /etc/cron.d/ai-sdr-reengage
#
# Re-engagement Agent (Sprint 12): раз в час дожимает молчащих
# лидов в окне 48-72ч одним коротким follow-up'ом.
#
# Время — :15 каждого часа (чтобы не конкурировать с :00-задачами).
# Без MAILTO — логи идут в /var/log/ai-sdr/reengage.log.
#
# Kill-switch: REENGAGEMENT_ENABLED=false в /etc/ai-sdr/.env → агент
# выходит сразу без действий (см. run_once в runner.py).
#
# Установка на VPS:
#   sudo cp /home/aisdr/app/deploy/cron.d/ai-sdr-reengage /etc/cron.d/
#   sudo chown root:root /etc/cron.d/ai-sdr-reengage
#   sudo chmod 644 /etc/cron.d/ai-sdr-reengage
#   sudo mkdir -p /var/log/ai-sdr && sudo chown aisdr:aisdr /var/log/ai-sdr

SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
MAILTO=""

15 * * * *  aisdr  cd /home/aisdr/app && /home/aisdr/app/.venv/bin/python -m backend.agents.re_engagement.runner >> /var/log/ai-sdr/reengage.log 2>&1
```

- [ ] **Step 11.2: Commit**

```bash
git add deploy/cron.d/ai-sdr-reengage
git commit -m "feat(reengage): cron.d файл — раз в час, :15"
```

---

## Task 12: Прогон всех тестов и финальный smoke

**Files:** нет, только проверки.

- [ ] **Step 12.1: Прогнать весь pytest**

Run: `pytest -q`
Expected: всё зелёное, без warnings о deprecated.

- [ ] **Step 12.2: Прогнать dry-run агента локально**

Подготовить `.env` локально, чтобы `REENGAGEMENT_ENABLED=false`. Затем:

Run: `python -m backend.agents.re_engagement.runner --dry-run`
Expected: вывод вида `reengage: запуск (dry_run=True), кандидатов=N` (где N=0 если нет лидов в окне; это нормально). Никаких писем не уходит.

- [ ] **Step 12.3: Проверить миграцию обратима**

Run: `alembic downgrade -1`
Expected: миграция откатилась, таблица `email_events` исчезла, поле `is_reengagement` удалено.

Run: `alembic upgrade head`
Expected: миграция применилась снова.

- [ ] **Step 12.4: Финальный commit (если что-то ещё накопилось)**

```bash
git status
# если есть uncommitted — закоммитить «chore: cleanup»; если чисто — пропустить
```

- [ ] **Step 12.5: Push**

```bash
git push origin feat/sprint11-link-shortener
```

Дальше — PR (отдельно, после ручного review кода).

---

## Roll-out на проде (после merge PR)

Это **не часть TDD-цикла**, а отдельная процедура для оператора (Михаила). Шаги по spec, секция «Roll-out»:

1. `alembic upgrade head` на VPS.
2. В `/etc/ai-sdr/.env` добавить:
   - `UNISENDER_WEBHOOK_SECRET=<сгенерированный 32-byte hex>`
   - `UNISENDER_WEBHOOK_HEADER_NAME=<уточнить в админке UniSender>`
   - `REENGAGEMENT_ENABLED=false` (на первом деплое)
3. Перезапустить backend (`systemctl restart ai-sdr-backend`).
4. В админке UniSender Go — включить трекинг открытий + подписать webhook на `https://api.aidigitalservice.ru/webhooks/unisender-event`.
5. Установить cron: `sudo cp deploy/cron.d/ai-sdr-reengage /etc/cron.d/ && sudo chown root:root /etc/cron.d/ai-sdr-reengage && sudo chmod 644 /etc/cron.d/ai-sdr-reengage`.
6. Smoke: послать через UI `send_one` тестовое письмо самому себе → открыть → кликнуть → `SELECT * FROM email_events ORDER BY received_at DESC LIMIT 5;` — увидеть 3 записи.
7. `REENGAGEMENT_ENABLED=true`, ручной запуск с `--dry-run`, проверить кандидатов.
8. Снять `--dry-run`, дать cron'у отработать. Мониторить 24ч.
