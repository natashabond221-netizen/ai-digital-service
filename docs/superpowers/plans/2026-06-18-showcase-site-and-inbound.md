# Сайт-витрина + приём заявок (гибрид по ИНН) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Построить публичный сайт-витрину для холодного трафика и приём заявок с гибридным входом по ИНН (ветка A → сразу в `leads`/BRIEFED + Pitch; ветка B → `inbound_leads` + ручная квалификация), замыкающий рекламу на существующую воронку.

**Architecture:** Две строго последовательные фазы. **Фаза 1 (бэкенд)** — фундамент: миграция, MX-валидация, Python-порт ROI, мост `okved → niche_type`, webhook `/webhooks/cold-lead` с ветвлением A/B, эндпоинт квалификации `/inbound/{id}/qualify`, уведомление. **Фаза 2 (фронт)** — потребитель: статичный `index.html`, холодная форма, UTM, деплой через nginx на VPS. Фронт подключается только к уже работающему endpoint.

**Tech Stack:** FastAPI (async), SQLAlchemy + Alembic + PostgreSQL (тесты на SQLite in-memory), Pydantic v2 / pydantic-settings, статичный HTML/CSS/JS без фреймворка, nginx на VPS.

## Global Constraints

Скопировано из спеки `docs/superpowers/specs/2026-06-18-showcase-site-design.md` и CLAUDE.md — действует на каждую задачу:

- **Строгий порядок фаз.** Фаза 1 завершена полностью → только потом Фаза 2. Не параллелить.
- **TDD.** Тест пишется и падает до реализации. Каждый шаг — проверяемый verify-критерий.
- **Тонкий UI/JS** (`feedback_thin_ui`): вся логика (расчёт ROI, маппинг ниш, перенос) в FastAPI. В JS/Streamlit — никакого расчёта/SQL/бизнес-логики.
- **Human-in-the-loop** (CLAUDE.md): любая внешняя отправка письма — ручная (оператор жмёт со вкладки). Деплой в прод — последним шагом, под контролем человека, ничего не публикуется автоматом.
- **Ниша по ОКВЭД, не из формы** (`feedback_pain_mapper_niche_okved`): `niche_type` из формы — лишь подсказка.
- **`inn` — PRIMARY KEY таблицы `leads`** (`backend/db/models.py:79`): холодный лид без ИНН не может быть строкой в `leads` → отдельная таблица `inbound_leads`.
- **JSONB-merge только через PG-оператор `||`** (`Lead.enrichment.op("||")(...)`), чтобы не затирать соседние ключи enrichment. Тесты прогоняют это через `register_sqlite_json_merge` (см. `tests/conftest.py`).
- **Сеть не валит систему** (CLAUDE.md): любые сетевые вызовы (DNS, DaData, LLM) в try-except; MX-проверка fail-open.
- **Хирургические изменения**: тёплый `roi.html` и webhook `/webhooks/audit-tilda` НЕ трогаем.
- **Backend на порту 8001** (`project_local_env`), команды Alembic оттуда же.
- **Известные точные значения из кода:**
  - `VALID_NICHE_TYPES` (`backend/agents/briefer/runner.py:64`): `manufacturing, legal, wholesale, services, seller, assistant`.
  - `VALID_PACKAGES` (`backend/services/niche_router.py:22-30`): `Авто-Сейлз, Авто-Юрист, Авто-Сервис, Авто-Пилорама, Авто-Бухгалтер, Авто-Селлер, Авто-Помощник`.
  - Обратный маппинг **уже существует**: `PACKAGE_TO_TYPE` в `backend/agents/pain_mapper/prompts.py` (7 пакетов → 7 niche_type, включая `accountant`).
  - `okved_to_package(okved, name=None, inn=None) -> str` (`niche_router.py:200`, sync).
  - `map_pain(inn, relax_threshold=False, use_cache=True, stats=None) -> PainVerdict | None` (`pain_mapper/runner.py:441`, async); пишет pitch в `enrichment["pain_verdict"]`.
  - `process_audit_async(db, inn, raw_answers, submitted_at=None, niche_type=None) -> dict` (`briefer/runner.py:1003`, async).
  - `safe_send_email(*, db, lead_inn, tx_id, subject, body, recipient_email, recipient_name, fio_director, template_version, is_reengagement=False) -> OutreachAttempt` (`backend/services/outreach_sender.py:44`, sync).
  - `get_db` импортируется `from backend.api.leads import get_db`.
  - `router = APIRouter(prefix="/webhooks", tags=["webhooks"])` (`backend/api/webhooks.py:43`).

---

# ФАЗА 1 — Бэкенд приёма заявок

## Task 0: Свести списки ниш и проверить биективность фактически (исследование)

**Цель:** ДО написания моста убедиться, что соответствие `VALID_PACKAGES` ↔ `VALID_NICHE_TYPES` биективно фактически — иначе мост неполон и это всплывёт сразу, а не на тесте. Эта задача исследовательская: код не меняем, фиксируем вывод.

**Files:**
- Read: `backend/agents/briefer/runner.py:58-72`, `backend/services/niche_router.py:22-30`, `backend/agents/pain_mapper/prompts.py` (константа `PACKAGE_TO_TYPE`)

**Interfaces:**
- Produces: подтверждённую таблицу соответствия пакет↔niche_type для Task 4; список расхождений (если есть).

- [ ] **Step 1: Выписать три списка рядом**

Открыть и выписать дословно:
- `VALID_NICHE_TYPES` = `("manufacturing", "legal", "wholesale", "services", "seller", "assistant")` — 6 значений.
- `VALID_PACKAGES` = 7 пакетов.
- `PACKAGE_TO_TYPE` из `pain_mapper/prompts.py`.

- [ ] **Step 2: Проверить биективность вручную**

Ожидаемое соответствие (свериться с `PACKAGE_TO_TYPE`):

| Пакет | niche_type |
|---|---|
| Авто-Пилорама | manufacturing |
| Авто-Юрист | legal |
| Авто-Сейлз | wholesale |
| Авто-Сервис | services |
| Авто-Бухгалтер | accountant |
| Авто-Селлер | seller |
| Авто-Помощник | assistant |

**Критический вывод:** `VALID_NICHE_TYPES` содержит 6 значений, но `PACKAGE_TO_TYPE` даёт 7 niche_type — лишний `accountant` (Авто-Бухгалтер) **отсутствует** в `VALID_NICHE_TYPES`. Это техдолг `project_accountant_niche_backlog` (accountant без вопросов/скоринга). Зафиксировать: мост может вернуть `accountant`, которого нет в whitelist Briefer → пересекается с Task 6.

- [ ] **Step 3: Зафиксировать вывод в комментарий-заметку для Task 4 и Task 6**

Записать вывод (в описание задачи плана при субагент-исполнении или в PR-заметку): «Мост строим на базе `PACKAGE_TO_TYPE`. Биективность 7↔7 на уровне пакетов есть. Но `VALID_NICHE_TYPES`=6 (без accountant) — это влияет на whitelist webhook (Task 6) и на скоринг Briefer для accountant. Для ветки A с ОКВЭД 69.20 (Авто-Бухгалтер→accountant) Briefer-скоринг неполон → см. Task 6 решение.»

**Verify:** вывод записан, расхождение `accountant` явно отмечено. Кода не меняли.

- [ ] **Step 4: Разведка Блокера 1 — достаёт ли `okved_to_package` ОКВЭД сам по ИНН?**

Прочитать тело `okved_to_package` (`niche_router.py:200`) и `_classify` (`:127`).

**Результат разведки (зафиксирован 2026-06-18):** `okved_to_package(okved, name, inn)` **НЕ достаёт ОКВЭД по ИНН** — `inn` используется только для телеметрии (`_record_decision`, best-effort). Классификация = `_classify(okved, name)`: при `okved=None` правила EXACT/CLASS (Step 1-2, по ОКВЭД) пропускаются, ниша определяется **только по `name`** (Step 3 KEYWORD) либо fallback «Авто-Помощник».

**Вывод: вызов `okved_to_niche(None, ...)` НАРУШАЕТ принцип `feedback_pain_mapper_niche_okved`** («ниша по ОКВЭД, не на глаз»): ИНН простаивает, ниша угадывается по названию. Следствие для плана:
- Перед мостом в ветке A (Task 7) и в квалификации (Task 8) **нужно достать ОКВЭД через DaData** `find_party_by_inn(inn)` → `data.get("okved")` (формат подтверждён: `hunter/runner.py:174`), и только потом `okved_to_niche(okved, name, inn)`.
- DaData-вызов обернуть в try-except (**fail-soft**): если DaData недоступна — деградируем на `name` (`okved=None`) как ЯВНЫЙ fallback с логом, а не как дефолт.
- `find_party_by_inn` — `async`, через `get_dadata_client()`; может бросить `DaDataError`/вернуть `None`.

**Verify:** результат разведки записан; решение «тянуть ОКВЭД из DaData, fail-soft» зафиксировано для Task 7 и Task 8.

---

## Task 1: Миграция — таблица `inbound_leads` + enum `inbound_status`

**Files:**
- Create: `alembic/versions/20260618_1000_inbound_leads.py`
- Modify: `backend/db/models.py` (добавить класс `InboundLead` и enum `InboundStatus`)
- Test: `tests/test_inbound_leads_model.py`

**Interfaces:**
- Produces:
  - `class InboundStatus(str, Enum)`: `NEW="new"`, `QUALIFIED="qualified"`, `SPAM="spam"`.
  - `class InboundLead(Base)` с полями: `id: Mapped[uuid.UUID]` (PK, default `uuid.uuid4`), `email: Mapped[str]` (NOT NULL, index), `phone: Mapped[str | None]`, `name: Mapped[str | None]`, `niche_type: Mapped[str | None]`, `roi_answers: Mapped[dict]` (JSONB, default dict), `computed_roi_rub: Mapped[int | None]`, `utm: Mapped[dict]` (JSONB, default dict), `status: Mapped[InboundStatus]` (SAEnum, default NEW, index), `qualified_lead_inn: Mapped[str | None]`, `created_at: Mapped[datetime]` (default func.now()), `last_activity_at: Mapped[datetime]` (default func.now(), onupdate func.now()).
  - Имя таблицы: `inbound_leads`.

- [ ] **Step 1: Написать падающий тест на модель**

```python
# tests/test_inbound_leads_model.py
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, InboundLead, InboundStatus
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    with SessionLocal() as s:
        yield s


def test_inbound_lead_defaults(session):
    row = InboundLead(email="cold@example.ru")
    session.add(row)
    session.commit()
    session.refresh(row)
    assert isinstance(row.id, uuid.UUID)
    assert row.status == InboundStatus.NEW
    assert row.roi_answers == {}
    assert row.utm == {}
    assert row.qualified_lead_inn is None
    assert row.created_at is not None
    assert row.last_activity_at is not None
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m pytest tests/test_inbound_leads_model.py -v`
Expected: FAIL с `ImportError: cannot import name 'InboundLead'`.

- [ ] **Step 3: Добавить модель и enum в `backend/db/models.py`**

Добавить рядом с другими моделями (после `class Lead`), повторяя стиль файла (импорты `uuid`, `JSONB`, `SAEnum`, `func` уже есть):

```python
class InboundStatus(str, Enum):
    """Статусы холодной заявки до квалификации в leads."""

    NEW = "new"
    QUALIFIED = "qualified"
    SPAM = "spam"


class InboundLead(Base):
    """Холодная заявка с сайта-витрины (ветка B — без ИНН).

    Живёт отдельно от leads: inn там PRIMARY KEY, у холодного лида ИНН нет.
    После квалификации (узнали ИНН) переносится в leads, status=qualified.
    """

    __tablename__ = "inbound_leads"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    phone: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str | None] = mapped_column(String(512))
    niche_type: Mapped[str | None] = mapped_column(String(32))
    roi_answers: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    computed_roi_rub: Mapped[int | None] = mapped_column(BigInteger)
    utm: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    status: Mapped[InboundStatus] = mapped_column(
        SAEnum(
            InboundStatus,
            name="inbound_status",
            values_callable=lambda enum_cls: [e.value for e in enum_cls],
        ),
        nullable=False,
        default=InboundStatus.NEW,
        index=True,
    )
    qualified_lead_inn: Mapped[str | None] = mapped_column(String(12), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    last_activity_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )
```

Проверить, что `BigInteger`, `String`, `DateTime`, `func`, `UUID`, `JSONB`, `SAEnum`, `Enum`, `Mapped`, `mapped_column` уже импортированы в файле (по разведке — да). Если `BigInteger` не импортирован — добавить в существующий блок импортов sqlalchemy.

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m pytest tests/test_inbound_leads_model.py -v`
Expected: PASS.

- [ ] **Step 5: Написать миграцию Alembic**

Найти текущую head-ревизию: `python -m alembic heads`. Использовать её как `down_revision`. Файл (повторяет стиль `20260506_1200_initial_leads.py` для create_table + enum):

```python
"""inbound_leads table + inbound_status enum (showcase site, branch B).

Revision ID: 20260618_1000
Revises: <ТЕКУЩИЙ_HEAD>
Create Date: 2026-06-18 10:00:00 UTC
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260618_1000"
down_revision: Union[str, None] = "<ТЕКУЩИЙ_HEAD>"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INBOUND_STATUSES = ("new", "qualified", "spam")


def upgrade() -> None:
    inbound_status = postgresql.ENUM(
        *INBOUND_STATUSES, name="inbound_status", create_type=False
    )
    inbound_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "inbound_leads",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("name", sa.String(length=512), nullable=True),
        sa.Column("niche_type", sa.String(length=32), nullable=True),
        sa.Column(
            "roi_answers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("computed_roi_rub", sa.BigInteger(), nullable=True),
        sa.Column(
            "utm",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("status", inbound_status, server_default="new", nullable=False),
        sa.Column("qualified_lead_inn", sa.String(length=12), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "last_activity_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inbound_leads_email", "inbound_leads", ["email"])
    op.create_index("ix_inbound_leads_status", "inbound_leads", ["status"])
    op.create_index(
        "ix_inbound_leads_qualified_lead_inn", "inbound_leads", ["qualified_lead_inn"]
    )


def downgrade() -> None:
    op.drop_index("ix_inbound_leads_qualified_lead_inn", table_name="inbound_leads")
    op.drop_index("ix_inbound_leads_status", table_name="inbound_leads")
    op.drop_index("ix_inbound_leads_email", table_name="inbound_leads")
    op.drop_table("inbound_leads")
    op.execute("DROP TYPE IF EXISTS inbound_status")
```

- [ ] **Step 6: Применить и откатить миграцию (verify чистоты)**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m alembic upgrade head && python -m alembic downgrade -1 && python -m alembic upgrade head`
Expected: все три команды без ошибок; `\d inbound_leads` показывает таблицу.

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260618_1000_inbound_leads.py tests/test_inbound_leads_model.py
git commit -m "feat(inbound): таблица inbound_leads + enum inbound_status"
```

---

## Task 2: MX-валидация email-домена (fail-open)

**Files:**
- Create: `backend/services/email_mx.py`
- Modify: `backend/requirements.txt` (добавить `dnspython`)
- Test: `tests/test_email_mx.py`

**Interfaces:**
- Produces: `def has_mx_record(email: str) -> bool` — sync. `True` если домен имеет MX-записи ИЛИ при любом сбое DNS (fail-open). `False` только при уверенном отсутствии MX (NXDOMAIN / no MX answer) или явно битом email.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_email_mx.py
from __future__ import annotations

from unittest.mock import patch

import dns.resolver

from backend.services.email_mx import has_mx_record


def test_valid_domain_has_mx():
    with patch("backend.services.email_mx.dns.resolver.resolve", return_value=["mx"]):
        assert has_mx_record("user@example.ru") is True


def test_no_mx_returns_false():
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.NoAnswer,
    ):
        assert has_mx_record("user@nodomain.tld") is False


def test_nxdomain_returns_false():
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.NXDOMAIN,
    ):
        assert has_mx_record("user@doesnotexist.tld") is False


def test_dns_timeout_fail_open():
    # DNS-сбой на НАШЕЙ стороне → не теряем живого клиента → True
    with patch(
        "backend.services.email_mx.dns.resolver.resolve",
        side_effect=dns.resolver.Timeout,
    ):
        assert has_mx_record("user@example.ru") is True


def test_malformed_email_false():
    assert has_mx_record("not-an-email") is False
    assert has_mx_record("") is False
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_email_mx.py -v`
Expected: FAIL с `ModuleNotFoundError: backend.services.email_mx` (и/или `dnspython` не установлен).

- [ ] **Step 3: Добавить зависимость и установить**

В `backend/requirements.txt` в блок «HTTP / async» (или новый блок «DNS») добавить строку:
```
dnspython
```
Установить: `python -m pip install dnspython`

- [ ] **Step 4: Реализовать `backend/services/email_mx.py`**

```python
"""MX-валидация домена email для холодной формы.

fail-open: при сбое DNS (таймаут/сеть) пропускаем заявку — не теряем
живого клиента из-за нашего DNS-сбоя; спам тогда ловит rate-limit.
"""
from __future__ import annotations

import dns.resolver
from loguru import logger


def has_mx_record(email: str) -> bool:
    """True если у домена есть MX (или при сбое DNS — fail-open).

    False только при уверенном отсутствии MX (NXDOMAIN/NoAnswer) или
    явно битом email.
    """
    if not email or "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    if not domain:
        return False
    try:
        answers = dns.resolver.resolve(domain, "MX")
        return bool(answers)
    except (dns.resolver.NoAnswer, dns.resolver.NXDOMAIN, dns.resolver.NoNameservers):
        return False
    except Exception as exc:  # таймаут, сеть, всё прочее — fail-open
        logger.warning("MX-проверка fail-open для {}: {}", domain, exc)
        return True
```

- [ ] **Step 5: Запустить тесты — убедиться, что проходят**

Run: `python -m pytest tests/test_email_mx.py -v`
Expected: 5 PASS.

- [ ] **Step 6: Commit**

```bash
git add backend/services/email_mx.py backend/requirements.txt tests/test_email_mx.py
git commit -m "feat(inbound): MX-валидация email с fail-open"
```

---

## Task 3: ROI Python-порт (только холодная ветка)

**Files:**
- Create: `backend/services/cold_roi.py`
- Test: `tests/test_cold_roi.py`
- Read (источник формул): `frontend/forms/roi.html` — функция `calculate()` и niche-блоки (поля `qra*`, `qrm*`, `qrl*`, `qrw*`, `qrs*`, `qrsl*`).

**Interfaces:**
- Produces: `def compute_cold_roi(niche_type: str | None, roi_answers: dict) -> int | None` — sync. Возвращает выгоду ₽/мес (int) или `None` при недостаточных/нечисловых данных. Формулы портированы 1:1 из JS `calculate()`.

**ВАЖНО (known techdebt из спеки):** это вторая копия формулы (первая — JS в `roi.html`, его НЕ трогаем). Числа должны совпадать с JS для тех же входов.

- [ ] **Step 1: Извлечь точные формулы из `roi.html`**

Прочитать `frontend/forms/roi.html`, найти `function calculate()` и выписать формулу для каждой ниши (множители, имена полей `name=...`). Зафиксировать в docstring новой функции. Пример для assistant (свериться с реальным кодом — поля `qra1_hours_per_day`, `qra2_people`, `qra3_salary`): `roi = hours_per_day * 21 * (salary/168) * people` или как в JS — **взять ровно как в JS**.

- [ ] **Step 2: Написать падающие тесты (числа = из JS для тех же входов)**

```python
# tests/test_cold_roi.py
from __future__ import annotations

from backend.services.cold_roi import compute_cold_roi


def test_assistant_roi_matches_js():
    # входы и ОЖИДАЕМОЕ значение взять прогоном JS calculate() в браузере/вручную
    answers = {"qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000"}
    result = compute_cold_roi("assistant", answers)
    assert result == EXPECTED_ASSISTANT  # подставить число из JS


def test_missing_fields_returns_none():
    assert compute_cold_roi("assistant", {}) is None


def test_non_numeric_returns_none():
    assert compute_cold_roi("assistant", {"qra1_hours_per_day": "abc"}) is None


def test_unknown_niche_falls_back_like_js():
    # JS дефолтит на manufacturing-ветку при неизвестном type — повторить
    answers = {"qrm1_hours_per_week": "10", "qrm2_people": "3", "qrm3_salary": "80000"}
    assert compute_cold_roi(None, answers) == EXPECTED_MANUFACTURING
```

`EXPECTED_*` заполнить реальными числами, полученными прогоном JS `calculate()` на тех же входах (Step 1).

- [ ] **Step 3: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_cold_roi.py -v`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 4: Реализовать `backend/services/cold_roi.py`**

Портировать формулы из JS 1:1. Каркас (тело — по фактическим формулам из Step 1):

```python
"""ROI-расчёт для ХОЛОДНОЙ ветки (порт формулы из frontend/forms/roi.html).

KNOWN TECHDEBT: дублирует JS calculate() в roi.html (тёплая ветка). Тёплый
roi.html НЕ трогаем. Унификация в единый бэк-расчёт — отдельный спринт.
Числа обязаны совпадать с JS для одинаковых входов (см. tests/test_cold_roi.py).
"""
from __future__ import annotations


def _to_int(value) -> int | None:
    try:
        return int(float(str(value).replace(" ", "").replace(",", ".")))
    except (TypeError, ValueError):
        return None


def compute_cold_roi(niche_type: str | None, roi_answers: dict) -> int | None:
    """Выгода ₽/мес или None при недостаточных данных. Порт JS calculate()."""
    niche = niche_type if niche_type in _CALCULATORS else "manufacturing"
    return _CALCULATORS[niche](roi_answers)


# Одна функция на нишу — формулы из roi.html. Пример (заменить реальными):
def _roi_assistant(a: dict) -> int | None:
    hours = _to_int(a.get("qra1_hours_per_day"))
    people = _to_int(a.get("qra2_people"))
    salary = _to_int(a.get("qra3_salary"))
    if None in (hours, people, salary):
        return None
    # ВЗЯТЬ ФОРМУЛУ ИЗ JS:
    return ...  # точное выражение из calculate()


_CALCULATORS = {
    "assistant": _roi_assistant,
    # manufacturing, legal, wholesale, services, seller — добавить аналогично
}
```

Реализовать все 6 ниш по JS. `compute_cold_roi(None, ...)` должна повторять JS-дефолт.

- [ ] **Step 5: Запустить тесты — PASS**

Run: `python -m pytest tests/test_cold_roi.py -v`
Expected: все PASS, числа совпадают с JS.

- [ ] **Step 6: Commit**

```bash
git add backend/services/cold_roi.py tests/test_cold_roi.py
git commit -m "feat(inbound): Python-порт ROI-формулы для холодной ветки (techdebt: дубль JS)"
```

---

## Task 4: Мост `okved → niche_type` + тест биективности

**Files:**
- Create: `backend/services/okved_niche_bridge.py`
- Test: `tests/test_okved_niche_bridge.py`
- Read: `backend/services/niche_router.py` (`okved_to_package`, `VALID_PACKAGES`), `backend/agents/pain_mapper/prompts.py` (`PACKAGE_TO_TYPE`), `backend/agents/briefer/runner.py` (`VALID_NICHE_TYPES`).

**Interfaces:**
- Consumes: `okved_to_package(okved, name, inn)` из `niche_router`; `PACKAGE_TO_TYPE` из `pain_mapper/prompts`; `find_party_by_inn(inn)` / `get_dadata_client()` из `backend/sources/dadata.py`.
- Produces:
  - `def okved_to_niche(okved: str | None, name: str | None = None, inn: str | None = None) -> str` — sync, чистый маппинг.
  - `async def resolve_niche_by_inn(inn: str, name: str | None = None) -> tuple[str, str | None]` — тянет ОКВЭД из DaData по ИНН (fail-soft) и возвращает `(niche_type, okved)`. Закрывает Блокер 1: ниша по ОКВЭД, а не по name. Используется в Task 7 (ветка A) и Task 8 (квалификация).

- [ ] **Step 1: Написать падающий тест (включая биективность)**

```python
# tests/test_okved_niche_bridge.py
from __future__ import annotations

from backend.agents.pain_mapper.prompts import PACKAGE_TO_TYPE
from backend.services.niche_router import VALID_PACKAGES
from backend.services.okved_niche_bridge import okved_to_niche


def test_legal_okved_maps_to_legal():
    assert okved_to_niche("69.10", name="Юрбюро", inn="7700000000") == "legal"


def test_accountant_okved_maps_to_accountant():
    assert okved_to_niche("69.20", name="Бухучёт", inn="7700000000") == "accountant"


def test_fallback_okved_maps_to_assistant():
    assert okved_to_niche(None, name="Нечто", inn="7700000000") == "assistant"


def test_bridge_completeness_bijection():
    # Каждый пакет из VALID_PACKAGES имеет niche_type, и наоборот.
    assert set(PACKAGE_TO_TYPE.keys()) == set(VALID_PACKAGES)
    # niche_type уникальны (биекция пакет↔niche)
    assert len(set(PACKAGE_TO_TYPE.values())) == len(VALID_PACKAGES)
```

Плюс тесты на async-обёртку `resolve_niche_by_inn` (Блокер 1 — ниша по ОКВЭД из DaData):

```python
# tests/test_resolve_niche_by_inn.py
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from backend.services.okved_niche_bridge import resolve_niche_by_inn


@pytest.mark.asyncio
async def test_resolve_uses_dadata_okved_not_name():
    # DaData отдаёт ОКВЭД 69.20 → accountant, ДАЖЕ если name намекает на другое
    fake = AsyncMock(return_value={"okved": "69.20"})
    with patch("backend.services.okved_niche_bridge.find_party_by_inn", fake):
        niche, okved = await resolve_niche_by_inn("7700000000", name="ООО Ромашка")
    assert okved == "69.20"
    assert niche == "accountant"


@pytest.mark.asyncio
async def test_resolve_fail_soft_on_dadata_error():
    # DaData упала → fail-soft: okved=None, ниша по name (явный fallback)
    with patch(
        "backend.services.okved_niche_bridge.find_party_by_inn",
        AsyncMock(side_effect=Exception("dadata down")),
    ):
        niche, okved = await resolve_niche_by_inn("7700000000", name="Юрбюро Право")
    assert okved is None
    assert niche == "legal"  # по keyword из name (явный деградированный путь)


@pytest.mark.asyncio
async def test_resolve_none_from_dadata_fail_soft():
    with patch(
        "backend.services.okved_niche_bridge.find_party_by_inn",
        AsyncMock(return_value=None),
    ):
        niche, okved = await resolve_niche_by_inn("7700000000", name="Нечто")
    assert okved is None
    assert niche == "assistant"  # fallback
```

(Проверить, что `pytest-asyncio` доступен — он используется существующими async-тестами; если нет, добавить в requirements в Step реализации.)

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_okved_niche_bridge.py tests/test_resolve_niche_by_inn.py -v`
Expected: FAIL (`ModuleNotFoundError` / `ImportError: resolve_niche_by_inn`).

- [ ] **Step 3: Реализовать `backend/services/okved_niche_bridge.py`**

```python
"""Мост ОКВЭД → niche_type.

okved_to_package() возвращает ИМЯ ПАКЕТА (Авто-Юрист), а воронка/формы/скоринг
работают с niche_type (legal). Этот мост соединяет их, переиспользуя готовый
PACKAGE_TO_TYPE (backend/agents/pain_mapper/prompts.py). Биективность пакет↔niche
проверяется тестом test_bridge_completeness_bijection.
"""
from __future__ import annotations

from loguru import logger

from backend.agents.pain_mapper.prompts import PACKAGE_TO_TYPE
from backend.services.niche_router import okved_to_package
from backend.sources.dadata import find_party_by_inn  # см. примечание ниже

# fallback-ниша если пакет почему-то не в маппинге (defense-in-depth)
_FALLBACK_NICHE = "assistant"


def okved_to_niche(
    okved: str | None, name: str | None = None, inn: str | None = None
) -> str:
    """ОКВЭД → niche_type через okved_to_package + PACKAGE_TO_TYPE (sync, чистый)."""
    package = okved_to_package(okved, name=name, inn=inn)
    return PACKAGE_TO_TYPE.get(package, _FALLBACK_NICHE)


async def resolve_niche_by_inn(
    inn: str, name: str | None = None
) -> tuple[str, str | None]:
    """Достать ОКВЭД из DaData по ИНН и вернуть (niche_type, okved).

    Закрывает Блокер 1: ниша определяется ПО ОКВЭД, а не по name.
    fail-soft: если DaData недоступна/вернула None — деградируем на name
    (okved=None) как ЯВНЫЙ fallback с логом, не как молчаливый дефолт.
    """
    okved: str | None = None
    try:
        data = await find_party_by_inn(inn)
        if data:
            okved = data.get("okved")
        if not okved:
            logger.warning(
                "resolve_niche_by_inn: DaData без ОКВЭД для inn={} → fallback на name", inn
            )
    except Exception as exc:  # сеть/DaData не валит приём — fail-soft
        logger.warning(
            "resolve_niche_by_inn: DaData упала для inn={} ({!r}) → fallback на name",
            inn, exc,
        )
    return okved_to_niche(okved, name=name, inn=inn), okved
```

**Примечание по импорту:** `find_party_by_inn` в коде — метод `DaDataClient`, не свободная функция. В реализации либо обернуть `get_dadata_client().find_party_by_inn(inn)` в модульную функцию `find_party_by_inn(inn)` внутри `dadata.py` (тонкая обёртка над singleton), либо импортировать `get_dadata_client` и звать метод. Тесты мокают `backend.services.okved_niche_bridge.find_party_by_inn` — выбрать вариант с импортируемым именем в этом модуле (alias на `get_dadata_client().find_party_by_inn`). Зафиксировать выбранный вариант при реализации.

- [ ] **Step 4: Запустить тесты — PASS**

Run: `python -m pytest tests/test_okved_niche_bridge.py tests/test_resolve_niche_by_inn.py -v`
Expected: все PASS. Если `test_bridge_completeness_bijection` падает — мост/маппинг неполон, ОСТАНОВИТЬСЯ и сверить списки (Task 0).

- [ ] **Step 5: Commit**

```bash
git add backend/services/okved_niche_bridge.py tests/test_okved_niche_bridge.py tests/test_resolve_niche_by_inn.py
git commit -m "feat(inbound): мост okved→niche_type + resolve_niche_by_inn (DaData, fail-soft) + тест биективности"
```

---

## Task 5: Настройки приёма заявок

**Files:**
- Modify: `backend/core/settings.py`
- Test: `tests/test_cold_lead_settings.py`

**Interfaces:**
- Produces новые поля `Settings`:
  - `cold_lead_dedup_window_seconds: int = 120` (окно защиты от двойного клика).
  - `cold_lead_rate_limit_per_min: int = 5` (заявок с одного IP в минуту).
  - `cold_lead_notify_email: str = "m.gorbunov@aidigitalservice.ru"`.

- [ ] **Step 1: Падающий тест**

```python
# tests/test_cold_lead_settings.py
from backend.core.settings import settings


def test_cold_lead_settings_defaults():
    assert settings.cold_lead_dedup_window_seconds == 120
    assert settings.cold_lead_rate_limit_per_min == 5
    assert settings.cold_lead_notify_email == "m.gorbunov@aidigitalservice.ru"
```

- [ ] **Step 2: Запустить — FAIL**

Run: `python -m pytest tests/test_cold_lead_settings.py -v`
Expected: FAIL (`AttributeError`).

- [ ] **Step 3: Добавить поля в `Settings`** (стиль файла — см. `briefer_score_threshold`)

```python
    # Cold-lead приём (сайт-витрина):
    cold_lead_dedup_window_seconds: int = 120  # защита от двойного клика
    cold_lead_rate_limit_per_min: int = 5      # заявок с одного IP в минуту
    cold_lead_notify_email: str = "m.gorbunov@aidigitalservice.ru"
```

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_cold_lead_settings.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/core/settings.py tests/test_cold_lead_settings.py
git commit -m "feat(inbound): настройки cold-lead (dedup, rate-limit, notify)"
```

---

## Task 6: Проверка техдолга whitelist niche_type для ветки A (исследование + защита)

**Цель:** убедиться, что ветка A не споткнётся о whitelist `VALID_NICHE_TYPES` (techdebt `project_niche_techdebt_whitelist`). По Task 0: мост может вернуть `accountant`, которого НЕТ в `VALID_NICHE_TYPES` (6 значений). Ветка A зовёт `process_audit_async(..., niche_type=...)` и `map_pain` — надо понять, что будет с `accountant`.

**Files:**
- Read: `backend/agents/briefer/runner.py` (как `calculate_score` обрабатывает niche_type не из своих веток — по разведке `None`/неизвестный → wholesale-fallback), `backend/agents/pain_mapper/runner.py` (использует `okved_to_package` сам).
- Test: `tests/test_branch_a_accountant_guard.py`

**Interfaces:**
- Consumes: `process_audit_async`, `okved_to_niche` (Task 4).
- Produces: подтверждённое поведение для `accountant` + тест-страховку.

- [ ] **Step 1: Установить фактическое поведение**

Прочитать `calculate_score(answers, niche_type)` (`briefer/runner.py:730`). По разведке: неизвестный/None niche → `_calculate_score_wholesale` (fallback). Значит `accountant` не упадёт, но получит wholesale-скоринг (неточный). Pain-Mapper определяет пакет сам через `okved_to_package` → для 69.20 даст «Авто-Бухгалтер» корректно. Вывод: **ветка A для accountant НЕ падает**, скоринг деградирует в wholesale-fallback — это приемлемо (известный техдолг accountant), pitch при этом корректен.

- [ ] **Step 2: Написать тест-страховку (фиксирует, что не падает и pitch генерится)**

```python
# tests/test_branch_a_accountant_guard.py
from backend.services.okved_niche_bridge import okved_to_niche


def test_accountant_niche_resolves():
    # 69.20 → accountant (через мост), не падает
    assert okved_to_niche("69.20", name="Бухучёт", inn="7700000000") == "accountant"


def test_accountant_not_in_briefer_whitelist_is_known():
    # Документируем техдолг: accountant вне VALID_NICHE_TYPES → wholesale-fallback в скоринге.
    from backend.agents.briefer.runner import VALID_NICHE_TYPES
    assert "accountant" not in VALID_NICHE_TYPES  # known techdebt, ветка A не падает
```

- [ ] **Step 3: Запустить — PASS** (Task 4 уже даёт `okved_to_niche`)

Run: `python -m pytest tests/test_branch_a_accountant_guard.py -v`
Expected: PASS.

- [ ] **Step 4: Зафиксировать решение в комментарии webhook (будет в Task 7)**

Заметка для Task 7: в ветке A передавать в `process_audit_async` niche_type из моста; для `accountant` скоринг деградирует в wholesale-fallback — это ОК (pitch от Pain-Mapper корректен). НЕ обнулять niche_type до `None` искусственно.

- [ ] **Step 5: Commit**

```bash
git add tests/test_branch_a_accountant_guard.py
git commit -m "test(inbound): страховка ветки A для accountant (whitelist техдолг)"
```

---

## Task 7: Webhook `/webhooks/cold-lead` с ветвлением A/B

**Files:**
- Modify: `backend/api/webhooks.py` (новый endpoint + хелперы; рядом с существующими, ничего не ломаем)
- Test: `tests/test_cold_lead_webhook.py`

**Interfaces:**
- Consumes: `_parse_payload` (есть), `has_mx_record` (Task 2), `compute_cold_roi` (Task 3), `okved_to_niche` (Task 4), `process_audit_async`, `map_pain`, `safe_send_email`, `InboundLead`/`InboundStatus` (Task 1), `settings` (Task 5), `get_db`.
- Produces:
  - `@router.post("/cold-lead", response_model=ColdLeadOut)` `async def cold_lead_webhook(request, db)`.
  - Pydantic `ColdLeadOut(BaseModel)`: `status: str` (`accepted_branch_a` | `accepted_branch_b` | `duplicate` | `rejected_mx` | `rejected_rate_limit`), `computed_roi_rub: int | None = None`, `inbound_id: str | None = None`, `lead_inn: str | None = None`.
  - In-memory rate-limiter (простой dict IP→timestamps; перезапуск процесса сбрасывает — приемлемо для старта).

**Логика (порядок строгий):**
1. `_parse_payload` → data.
2. Probe-маркер `test=test` → вернуть `ColdLeadOut(status="accepted_branch_b")` 200 (как audit probe).
3. Достать `email` (обязателен), `inn_raw` (опц.), `name`, `phone`, `niche_form` (подсказка), `utm` (из ключей `utm_*`), `roi_answers` (несервисные поля).
4. Rate-limit по `request.client.host` → если превышен, вернуть `rejected_rate_limit` (НЕ 4xx, чтобы не ретраили; статус в теле).
5. MX: `has_mx_record(email)` == False → `rejected_mx`.
6. **Ветвление по ИНН:** `inn_valid = inn_raw.isdigit() and len(inn_raw) in (10,12)`.
   - **Ветка A** (`inn_valid`): `niche = okved_to_niche(...)` — но ОКВЭД берём из DaData по ИНН (если доступно) либо None→fallback; создать/получить Lead с `inn`, stage BRIEFED через `process_audit_async(db, inn, roi_answers, niche_type=niche)`; затем `await map_pain(inn)` (кладёт pitch в enrichment); **письмо НЕ слать**; вернуть `accepted_branch_a` + `computed_roi_rub` + `lead_inn`.
   - **Ветка B**: дедуп по email (см. ниже) → создать/обновить `InboundLead`; `computed_roi_rub = compute_cold_roi(niche_form, roi_answers)`; уведомление через `safe_send_email`; вернуть `accepted_branch_b` + `computed_roi_rub` + `inbound_id`.
7. **Дедуп ветки B:** если есть `InboundLead` по email со статусом NEW/QUALIFIED → обновить (`roi_answers`/`utm`/`computed_roi_rub`/`last_activity_at`), не создавать новую → `status="duplicate"`.

- [ ] **Step 1: Написать падающие тесты (паттерн `test_unisender_webhook_endpoint.py` — SQLite + TestClient + dependency_overrides)**

```python
# tests/test_cold_lead_webhook.py
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus, Lead
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _always_mx_ok():
    with patch("backend.api.webhooks.has_mx_record", return_value=True):
        yield


def test_branch_b_no_inn_creates_inbound(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={
        "email": "cold@example.ru", "type": "assistant",
        "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        "utm_source": "yandex", "utm_campaign": "test",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_b"
    assert body["computed_roi_rub"] is not None  # посчитан на бэке
    with db_factory() as s:
        rows = s.scalars(select(InboundLead)).all()
        assert len(rows) == 1
        assert rows[0].status == InboundStatus.NEW
        assert rows[0].utm.get("utm_source") == "yandex"
        leads = s.scalars(select(Lead)).all()
        assert leads == []  # в leads ничего


def test_branch_a_valid_inn_creates_lead_briefed_no_email(client, db_factory):
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain(*a, **k): return None
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain) as p_pain, \
         patch("backend.api.webhooks.safe_send_email") as p_send, \
         patch("backend.api.webhooks._notify_branch_a") as p_notify:
        r = client.post("/webhooks/cold-lead", data={
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None
    assert body["lead_inn"] == "7700000000"
    p_send.assert_not_called()           # письмо НЕ ушло (отправка ручная)
    p_pain.assert_called_once()          # pitch сгенерён
    p_notify.assert_called_once()        # оператор уведомлён (Замечание 3б)
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []  # в inbound пусто


def test_branch_a_map_pain_failure_still_returns_roi(client, db_factory):
    # Замечание 3а: падение map_pain не ломает показ ROI посетителю
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain_boom(*a, **k): raise RuntimeError("LLM down")
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain_boom), \
         patch("backend.api.webhooks._notify_branch_a"):
        r = client.post("/webhooks/cold-lead", data={
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None  # ROI показан, несмотря на падение pitch


def test_invalid_inn_goes_branch_b_not_400(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={
        "email": "x@example.ru", "inn": "123", "type": "legal",
        "qrl1_docs_per_month": "50", "qrl2_minutes_per_doc": "45", "qrl3_hourly_rate": "1500",
    })
    assert r.status_code == 200
    assert r.json()["status"] == "accepted_branch_b"


def test_no_mx_rejected(client, db_factory):
    with patch("backend.api.webhooks.has_mx_record", return_value=False):
        r = client.post("/webhooks/cold-lead", data={"email": "x@bad.tld"})
    assert r.status_code == 200
    assert r.json()["status"] == "rejected_mx"
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []


def test_dedup_same_email_updates_not_creates(client, db_factory):
    payload = {"email": "dup@example.ru", "type": "assistant",
               "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000"}
    client.post("/webhooks/cold-lead", data=payload)
    payload["qra1_hours_per_day"] = "5"
    r2 = client.post("/webhooks/cold-lead", data=payload)
    assert r2.json()["status"] == "duplicate"
    with db_factory() as s:
        assert len(s.scalars(select(InboundLead)).all()) == 1
```

- [ ] **Step 2: Запустить — FAIL**

Run: `python -m pytest tests/test_cold_lead_webhook.py -v`
Expected: FAIL (`404` на `/webhooks/cold-lead` — endpoint не существует).

- [ ] **Step 3: Реализовать endpoint в `backend/api/webhooks.py`**

Добавить импорты в начало файла:
```python
import time as _time
from backend.db.models import InboundLead, InboundStatus
from backend.services.email_mx import has_mx_record
from backend.services.cold_roi import compute_cold_roi
from backend.services.okved_niche_bridge import resolve_niche_by_inn
from backend.agents.pain_mapper.runner import map_pain
from backend.agents.briefer.runner import process_audit_async
from backend.services.outreach_sender import safe_send_email
```

Pydantic-схема (рядом с `AuditSubmissionOut`):
```python
class ColdLeadOut(BaseModel):
    status: str
    computed_roi_rub: int | None = None
    inbound_id: str | None = None
    lead_inn: str | None = None
```

Простой rate-limiter (модульный уровень):
```python
_RATE_BUCKET: dict[str, list[float]] = {}

def _rate_ok(ip: str, limit_per_min: int) -> bool:
    now = _time.time()
    window = [t for t in _RATE_BUCKET.get(ip, []) if now - t < 60]
    if len(window) >= limit_per_min:
        _RATE_BUCKET[ip] = window
        return False
    window.append(now)
    _RATE_BUCKET[ip] = window
    return True
```

Endpoint (реализовать логику из «Логика» выше; UTM-сбор и сервисные ключи — повторить паттерн `_extract_audit_submission`):
```python
@router.post("/cold-lead", response_model=ColdLeadOut)
async def cold_lead_webhook(request: Request, db: Session = Depends(get_db)) -> ColdLeadOut:
    raw, data = await _parse_payload(request)
    if data.get("test") == "test" and len(data) <= 2:
        return ColdLeadOut(status="accepted_branch_b")

    email = (data.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email_required")

    ip = request.client.host if request.client else "unknown"
    if not _rate_ok(ip, settings.cold_lead_rate_limit_per_min):
        return ColdLeadOut(status="rejected_rate_limit")

    if not has_mx_record(email):
        return ColdLeadOut(status="rejected_mx")

    inn_raw = (data.get("inn") or "").strip()
    inn_valid = inn_raw.isdigit() and len(inn_raw) in (10, 12)

    SERVICE = {"email", "inn", "name", "phone", "type", "test", "submitted_at"}
    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    roi_answers = {k: v for k, v in data.items() if k not in SERVICE and not k.startswith("utm_")}
    niche_form = (data.get("type") or "").strip().lower() or None

    if inn_valid:
        # Ветка A: ниша ПО ОКВЭД из DaData (Блокер 1), fail-soft на name.
        niche, _okved = await resolve_niche_by_inn(inn_raw, name=data.get("name"))
        roi = compute_cold_roi(niche, roi_answers)
        # Лид заводится + BRIEFED. process_audit_async создаёт/находит лид по inn.
        await process_audit_async(db=db, inn=inn_raw, raw_answers=roi_answers, niche_type=niche)
        # Pitch — падучий LLM-вызов: НЕ должен ломать показ ROI посетителю.
        try:
            await map_pain(inn_raw)  # pitch в enrichment; письмо НЕ шлём
        except Exception as exc:  # noqa: BLE001 — pitch догенерим позже, ROI важнее
            logger.warning("cold-lead ветка A: map_pain упал для {}: {!r}", inn_raw, exc)
        # Уведомление оператора и для горячего лида с сайта (Замечание 3б).
        _notify_branch_a(db, inn=inn_raw, email=email, niche=niche, roi=roi)
        return ColdLeadOut(status="accepted_branch_a", computed_roi_rub=roi, lead_inn=inn_raw)

    # Ветка B
    roi = compute_cold_roi(niche_form, roi_answers)
    existing = db.scalars(
        select(InboundLead).where(
            InboundLead.email == email,
            InboundLead.status.in_([InboundStatus.NEW, InboundStatus.QUALIFIED]),
        )
    ).first()
    if existing:
        existing.roi_answers = roi_answers
        existing.utm = utm
        existing.computed_roi_rub = roi
        db.commit()
        return ColdLeadOut(status="duplicate", computed_roi_rub=roi, inbound_id=str(existing.id))

    row = InboundLead(
        email=email, phone=data.get("phone"), name=data.get("name"),
        niche_type=niche_form, roi_answers=roi_answers, computed_roi_rub=roi, utm=utm,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    _notify_cold_lead(db, row)  # вторичное уведомление (Task 8)
    return ColdLeadOut(status="accepted_branch_b", computed_roi_rub=roi, inbound_id=str(row.id))
```

Добавить `from sqlalchemy import select` если не импортирован. `_notify_cold_lead(db, row)` (ветка B) и `_notify_branch_a(db, inn, email, niche, roi)` (ветка A) реализуются в Task 8 (обе через `safe_send_email`, обёрнуты в try-except — уведомление вторично и не валит приём). На время Task 7 — заглушки `def _notify_cold_lead(db, row): ...` и `def _notify_branch_a(db, **kw): ...`; тесты мокают всё внешнее (`map_pain`, `process_audit_async`, `safe_send_email`, `resolve_niche_by_inn`).

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_cold_lead_webhook.py -v`
Expected: 6 PASS (branch_b, branch_a, branch_a_map_pain_failure, invalid_inn, no_mx, dedup).

- [ ] **Step 5: Прогнать весь webhook-suite (регрессия тёплой ветки)**

Run: `python -m pytest tests/ -k webhook -v`
Expected: новые + старые (`audit-tilda`, `unisender`) PASS — тёплую ветку не сломали.

- [ ] **Step 6: Commit**

```bash
git add backend/api/webhooks.py tests/test_cold_lead_webhook.py
git commit -m "feat(inbound): webhook /cold-lead с ветвлением A/B по ИНН"
```

---

## Task 8: Эндпоинт квалификации `/inbound/{id}/qualify` + уведомление

**Files:**
- Create: `backend/api/inbound.py` (новый router `prefix="/inbound"`)
- Modify: `backend/main.py` (include новый router), `backend/api/webhooks.py` (реализовать `_notify_cold_lead`)
- Test: `tests/test_inbound_qualify.py`

**Interfaces:**
- Consumes: `InboundLead`/`InboundStatus`, `Lead`/`LeadStage`, `resolve_niche_by_inn` (Task 4, async, ниша по ОКВЭД), `process_audit_async`, `map_pain`, `get_db`, `safe_send_email`, `settings`.
- Produces:
  - `@router.get("")` `def list_inbound(db)` → список `InboundLead` со `status=new` (для Streamlit-вкладки).
  - `@router.post("/{inbound_id}/qualify")` `async def qualify(inbound_id, body: QualifyIn, db)` → переносит в `leads` (атомарно, Блокер 2).
  - `QualifyIn(BaseModel)`: `inn: str`.
  - `QualifyOut(BaseModel)`: `status: str` (`qualified` | `collision`), `lead_inn: str`, `existing_stage: str | None`.
  - `_notify_cold_lead(db, row)` (ветка B) и `_notify_branch_a(db, *, inn, email, niche, roi)` (ветка A) в webhooks.py — вторичные письма через `safe_send_email`, оба в try-except.

- [ ] **Step 1: Падающие тесты**

```python
# tests/test_inbound_qualify.py
from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus, Lead, LeadStage
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def db_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


def _seed_inbound(db_factory, email="cold@example.ru"):
    with db_factory() as s:
        row = InboundLead(email=email, name="Холодный", roi_answers={"qra1_hours_per_day": "3"})
        s.add(row); s.commit(); s.refresh(row)
        return str(row.id)


def test_qualify_happy_path_creates_briefed_lead(client, db_factory):
    iid = _seed_inbound(db_factory)
    async def _resolve(*a, **k): return ("legal", "69.10")
    async def _a(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _p(*a, **k): return None
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.inbound.process_audit_async", side_effect=_a), \
         patch("backend.api.inbound.map_pain", side_effect=_p):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "qualified"
    assert body["lead_inn"] == "7700000000"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead is not None
        assert lead.stage == LeadStage.BRIEFED
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED
        assert inb.qualified_lead_inn == "7700000000"


def test_qualify_atomic_when_map_pain_fails(client, db_factory):
    # Блокер 2: падение LLM ПОСЛЕ фиксации не откатывает перенос.
    iid = _seed_inbound(db_factory)
    async def _resolve(*a, **k): return ("legal", "69.10")
    async def _a(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _boom(*a, **k): raise RuntimeError("LLM down")
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.inbound.process_audit_async", side_effect=_a), \
         patch("backend.api.inbound.map_pain", side_effect=_boom):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    assert r.status_code == 200
    assert r.json()["status"] == "qualified"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead is not None              # лид перенесён
        assert lead.stage == LeadStage.BRIEFED
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED   # статус зафиксирован атомарно
        assert inb.qualified_lead_inn == "7700000000"


def test_qualify_collision_does_not_rollback_stage(client, db_factory):
    iid = _seed_inbound(db_factory)
    with db_factory() as s:
        s.add(Lead(inn="7700000000", name="Уже есть", stage=LeadStage.REPLIED_HOT))
        s.commit()
    async def _resolve(*a, **k): return ("legal", "69.10")
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    body = r.json()
    assert body["status"] == "collision"
    assert body["existing_stage"] == "replied_hot"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead.stage == LeadStage.REPLIED_HOT  # стадия НЕ откатана
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED


def test_list_inbound_returns_new_only(client, db_factory):
    _seed_inbound(db_factory, "a@example.ru")
    r = client.get("/inbound")
    assert r.status_code == 200
    assert len(r.json()["items"]) == 1
```

- [ ] **Step 2: Запустить — FAIL**

Run: `python -m pytest tests/test_inbound_qualify.py -v`
Expected: FAIL (`404`).

- [ ] **Step 3: Реализовать `backend/api/inbound.py`**

```python
"""API приёма/квалификации холодных заявок (вкладка «Входящие холодные»)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from loguru import logger

from backend.agents.briefer.runner import process_audit_async
from backend.agents.pain_mapper.runner import map_pain
from backend.api.leads import get_db
from backend.db.models import InboundLead, InboundStatus, Lead, LeadStage
from backend.services.okved_niche_bridge import resolve_niche_by_inn

router = APIRouter(prefix="/inbound", tags=["inbound"])


class QualifyIn(BaseModel):
    inn: str


class QualifyOut(BaseModel):
    status: str
    lead_inn: str
    existing_stage: str | None = None


@router.get("")
def list_inbound(db: Session = Depends(get_db)) -> dict:
    rows = db.scalars(
        select(InboundLead).where(InboundLead.status == InboundStatus.NEW)
    ).all()
    return {"items": [
        {
            "id": str(r.id), "email": r.email, "phone": r.phone, "name": r.name,
            "niche_type": r.niche_type, "roi_answers": r.roi_answers,
            "computed_roi_rub": r.computed_roi_rub, "created_at": r.created_at.isoformat(),
        } for r in rows
    ]}


@router.post("/{inbound_id}/qualify", response_model=QualifyOut)
async def qualify(inbound_id: str, body: QualifyIn, db: Session = Depends(get_db)) -> QualifyOut:
    inn = body.inn.strip()
    if not (inn.isdigit() and len(inn) in (10, 12)):
        raise HTTPException(status_code=400, detail="invalid_inn")
    row = db.get(InboundLead, uuid.UUID(inbound_id))
    if not row:
        raise HTTPException(status_code=404, detail="inbound_not_found")

    # Ниша ПО ОКВЭД из DaData (Блокер 1), fail-soft на name.
    niche, _okved = await resolve_niche_by_inn(inn, name=row.name)
    existing = db.get(Lead, inn)

    if existing:
        # Коллизия — асимметричная защита: контакты обновить, стадию НЕ откатывать.
        if row.email and not existing.email:
            existing.email = row.email
        if row.phone and not existing.phone:
            existing.phone = row.phone
        existing.enrichment = {**(existing.enrichment or {}), "cold_roi_answers": row.roi_answers}
        row.status = InboundStatus.QUALIFIED
        row.qualified_lead_inn = inn
        db.commit()
        return QualifyOut(status="collision", lead_inn=inn, existing_stage=existing.stage.value)

    # Блокер 2 — атомарность: создание лида И смена статуса inbound в ОДНОМ коммите.
    # Иначе при падении LLM между ними лид окажется в leads, а inbound останется new
    # → повторная квалификация уткнётся в собственный недозавершённый перенос
    # (нарушение feedback_idempotent_send_pattern). Лид заводим сразу BRIEFED +
    # roi_answers/niche в enrichment, чтобы перенос был самодостаточным без LLM.
    lead = Lead(
        inn=inn,
        name=row.name or "—",
        email=row.email,
        phone=row.phone,
        stage=LeadStage.BRIEFED,
        enrichment={"cold_roi_answers": row.roi_answers, "cold_niche_type": niche},
    )
    db.add(lead)
    row.status = InboundStatus.QUALIFIED
    row.qualified_lead_inn = inn
    db.commit()  # ← атомарная фиксация переноса; дальше — только падучие LLM-вызовы

    # Скоринг + pitch — ПОСЛЕ фиксации, в try-except. Их падение НЕ откатывает
    # перенос: лид уже корректно в leads (BRIEFED), pitch догенерим отдельно.
    try:
        await process_audit_async(db=db, inn=inn, raw_answers=row.roi_answers, niche_type=niche)
        await map_pain(inn)
    except Exception as exc:  # noqa: BLE001 — перенос состоялся, pitch не критичен
        logger.warning("qualify: post-commit LLM упал для {}: {!r} (лид перенесён, pitch позже)", inn, exc)

    return QualifyOut(status="qualified", lead_inn=inn)
```

- [ ] **Step 4: Подключить router в `backend/main.py`**

Добавить рядом с другими `include_router`:
```python
from backend.api.inbound import router as inbound_router
app.include_router(inbound_router)
```

- [ ] **Step 5: Реализовать `_notify_cold_lead` и `_notify_branch_a` в `backend/api/webhooks.py`**

Оба уведомления вторичны (источник истины — вкладка/БД, не почта) и обёрнуты в try-except, чтобы не валить приём заявки. `_notify_branch_a` закрывает Замечание 3б: горячий лид ветки A тоже даёт сигнал оператору.

```python
def _notify_cold_lead(db: Session, row: InboundLead) -> None:
    """Вторичное уведомление по ветке B (источник истины — вкладка, не почта)."""
    try:
        safe_send_email(
            db=db,
            lead_inn=f"inbound:{row.id}",
            tx_id=f"inbound-notify:{row.id}",
            subject="Новая заявка с сайта (нужен ИНН)",
            body=f"Email: {row.email}\nНиша(подсказка): {row.niche_type}\nROI: {row.computed_roi_rub}",
            recipient_email=settings.cold_lead_notify_email,
            recipient_name="Оператор",
            fio_director=None,
            template_version="cold-lead-notify-v1",
        )
    except Exception as exc:  # уведомление вторично — не валим приём заявки
        logger.warning("cold-lead notify (branch B) failed for {}: {}", row.id, exc)


def _notify_branch_a(db: Session, *, inn: str, email: str, niche: str, roi: int | None) -> None:
    """Вторичное уведомление по ветке A: горячий лид с сайта уже в leads (BRIEFED),
    pitch на столе — оператор должен дать сигнал на ручную отправку (Замечание 3б)."""
    try:
        safe_send_email(
            db=db,
            lead_inn=inn,
            tx_id=f"branch-a-notify:{inn}",
            subject="Горячий лид с сайта (ИНН известен, pitch готов)",
            body=f"ИНН: {inn}\nEmail: {email}\nНиша: {niche}\nROI: {roi}\nЛид в leads (BRIEFED), pitch в карточке. Отправка — вручную.",
            recipient_email=settings.cold_lead_notify_email,
            recipient_name="Оператор",
            fio_director=None,
            template_version="branch-a-notify-v1",
        )
    except Exception as exc:  # вторично — не валим приём
        logger.warning("cold-lead notify (branch A) failed for {}: {}", inn, exc)
```

- [ ] **Step 6: Запустить тесты — PASS**

Run: `python -m pytest tests/test_inbound_qualify.py -v`
Expected: 4 PASS (happy, atomic-on-map_pain-fail, collision, list).

- [ ] **Step 7: Полный прогон Фазы 1**

Run: `python -m pytest tests/ -v`
Expected: вся сюита зелёная (новые + существующие).

- [ ] **Step 8: Commit**

```bash
git add backend/api/inbound.py backend/main.py backend/api/webhooks.py tests/test_inbound_qualify.py
git commit -m "feat(inbound): /inbound qualify+list + вторичное уведомление"
```

---

## Task 9: Streamlit-вкладка «Входящие холодные» (тонкий UI)

**Files:**
- Modify: `frontend/streamlit_app.py` (новая вкладка + рендер-функция)

**Interfaces:**
- Consumes: `_api_get("/inbound")`, `_api_post(f"/inbound/{id}/qualify", {"inn": ...})` — хелперы уже есть.
- Produces: вкладка `tab_inbound` с таблицей `new`-заявок и формой ввода ИНН на квалификацию.

- [ ] **Step 1: Добавить вкладку в `st.tabs`**

Найти `st.tabs([...])` (по разведке — строки ~1296) и добавить пятую вкладку:
```python
tab_inbox, tab_review, tab_weights, tab_hunter, tab_inbound = st.tabs(
    ["📋 Inbox", "🔔 Требует внимания", "⚖️ Веса", "🔎 Hunter", "📨 Входящие холодные"]
)
```

- [ ] **Step 2: Реализовать `render_inbound()` (только рендер + вызовы API)**

```python
def render_inbound() -> None:
    st.subheader("Входящие холодные заявки")
    data = _api_get("/inbound")
    items = data.get("items", [])
    if not items:
        st.info("Нет новых холодных заявок.")
        return
    for it in items:
        with st.expander(f"{it['email']} · {it.get('niche_type') or '—'} · ROI {it.get('computed_roi_rub') or '—'} ₽/мес"):
            st.json(it["roi_answers"])
            inn = st.text_input("ИНН для квалификации", key=f"inn_{it['id']}")
            if st.button("Квалифицировать → leads", key=f"q_{it['id']}"):
                resp = _api_post(f"/inbound/{it['id']}/qualify", {"inn": inn}, timeout=60.0)
                if resp.get("status") == "collision":
                    st.warning(f"Лид уже есть, стадия {resp.get('existing_stage')} — стадия не откатана.")
                else:
                    st.success(f"Квалифицирован → leads ({resp.get('lead_inn')}), стадия BRIEFED, pitch на столе.")
```

И вызвать в блоке вкладки:
```python
with tab_inbound:
    render_inbound()
```

- [ ] **Step 3: Verify вручную (Streamlit локально)**

Запустить backend (8001) и Streamlit, открыть вкладку. Поскольку Streamlit без юнит-тестов — verify ручной: вкладка отображается, пустой список даёт info, при наличии заявки видна карточка. (Логики в UI нет — только рендер и вызовы API.)
Run backend: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && uvicorn backend.main:app --port 8001`
Run UI: `AIDS_API_BASE=http://127.0.0.1:8001 streamlit run frontend/streamlit_app.py`
Expected: вкладка «📨 Входящие холодные» открывается без ошибок.

- [ ] **Step 4: Commit**

```bash
git add frontend/streamlit_app.py
git commit -m "feat(inbound): Streamlit-вкладка Входящие холодные (тонкий UI)"
```

---

# ФАЗА 2 — Сайт-витрина (только после полной Фазы 1)

> Подключается к РАБОТАЮЩЕМУ `/webhooks/cold-lead`. Контент кейсов/продуктов — из реальных источников (`docs/cases/templates/case_study.html`), ноль плейсхолдеров.

## Task 10: Статичный каркас сайта + дизайн-токены

**Files:**
- Create: `frontend/site/index.html`, `frontend/site/assets/site.css`, `frontend/site/assets/site.js`
- Read: `frontend/forms/assets/style.css` (дизайн-токены), `docs/cases/templates/case_study.html` (контент кейсов).

**Interfaces:**
- Produces: одностраничный сайт со структурой (вариант A): Hero(тёмный) → Как работает(3 шага) → 7 продуктов → Кейсы → Блок выгоды+CTA → Подвал(тёмный).

- [ ] **Step 1: Создать `site.css` с дизайн-токенами**

Перенести из `frontend/forms/assets/style.css` переменные в `:root` (цвета `#2563eb`, `#eef1f6`, `#0b1220`, `#60a5fa`, шрифты Manrope/Space Grotesk), классы `.card`, `.btn`. Hero/подвал — тёмная секция (`background:#0b1220`), середина светлая (`#eef1f6`).

- [ ] **Step 2: Создать `index.html` со всеми 6 секциями**

Hero: «Превращаем рутину бизнеса в работу ИИ-агентов», подзаголовок про РФ/ЕАЭС, кнопка «Посчитать выгоду →» (ведёт к форме, Task 12). 7 продуктов — карточки из `VALID_PACKAGES`. Кейсы — 3 шт с честными бейджами (в проде / личный R&D / R&D-PoC) из `case_study.html`. Подвал — контакты.

- [ ] **Step 3: Verify — открыть в браузере**

Run: `open frontend/site/index.html`
Expected: страница рендерится, все 6 секций на месте, кейсы/продукты реальные (без «TODO/lorem»).

- [ ] **Step 4: Commit**

```bash
git add frontend/site/index.html frontend/site/assets/site.css frontend/site/assets/site.js
git commit -m "feat(site): каркас сайта-витрины (6 секций, дизайн-токены)"
```

---

## Task 11: Анимации уровня 2 (scroll-reveal + hover, с reduced-motion)

**Files:**
- Modify: `frontend/site/assets/site.js`, `frontend/site/assets/site.css`

**Interfaces:**
- Produces: scroll-reveal через IntersectionObserver; hover на карточках (приподнимание+тень); парение иконок; на мобиле и `prefers-reduced-motion` тяжёлое движение выключено.

- [ ] **Step 1: scroll-reveal JS (IntersectionObserver, ~30 строк)**

```javascript
// site.js
(function () {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  var io = new IntersectionObserver(function (entries) {
    entries.forEach(function (e) {
      if (e.isIntersecting) { e.target.classList.add('revealed'); io.unobserve(e.target); }
    });
  }, { threshold: 0.12 });
  document.querySelectorAll('.reveal').forEach(function (el) { io.observe(el); });
})();
```

- [ ] **Step 2: CSS reveal + hover + reduced-motion**

```css
.reveal { opacity: 0; transform: translateY(14px); transition: opacity .6s, transform .6s; }
.reveal.revealed { opacity: 1; transform: none; }
.card { transition: transform .2s, box-shadow .2s; }
.card:hover { transform: translateY(-4px); box-shadow: 0 14px 30px -12px rgba(37,99,235,.4); }
@keyframes float { 0%,100%{transform:translateY(0);} 50%{transform:translateY(-6px);} }
.product-icon { animation: float 3s ease-in-out infinite; }
@media (max-width: 640px), (prefers-reduced-motion: reduce) {
  .product-icon { animation: none; }
  .reveal { opacity: 1; transform: none; }
}
```

- [ ] **Step 3: Verify — браузер + эмуляция reduced-motion**

Run: `open frontend/site/index.html`
Expected: при скролле блоки всплывают; hover приподнимает карточки. В DevTools (Rendering → emulate prefers-reduced-motion: reduce) — анимации выключены, контент виден.

- [ ] **Step 4: Commit**

```bash
git add frontend/site/assets/site.js frontend/site/assets/site.css
git commit -m "feat(site): анимации уровня 2 (reveal+hover, reduced-motion)"
```

---

## Task 12: Холодная форма (поля + UTM + показ ROI из ответа)

**Files:**
- Create: `frontend/site/form.html` (или секция-модалка в index.html), `frontend/site/assets/form-cold.js`
- Read: `frontend/forms/assets/form.js` (`parseParams`), `frontend/forms/roi.html` (модалка результата).

**Interfaces:**
- Consumes: `POST /webhooks/cold-lead`.
- Produces: форма с полями email(обяз.) / выбор ниши / ИНН(опц.) / название компании-сайт / 1-2 поля ROI-затравки; UTM из URL в скрытые поля; показ `computed_roi_rub` из ответа в модалке (для обеих веток).

- [ ] **Step 1: Разметка формы**

Поля: `email` (required), `<select name="type">` (6 ниш), `inn` (опц.), `company` (название/сайт), 1-2 поля ROI-затравки под выбранную нишу. Скрытые поля `utm_*`. Модалка результата — переиспользовать стиль `.modal`/`.modal-overlay` из `style.css`.

- [ ] **Step 2: JS — UTM-парсинг + submit + показ ROI**

```javascript
function parseUtm() {
  var p = new URL(document.URL).searchParams, out = {};
  ['utm_source','utm_medium','utm_campaign','utm_content','utm_term'].forEach(function (k) {
    var v = (p.get(k) || '').trim(); if (v) out[k] = v;
  });
  return out;
}
form.addEventListener('submit', function (ev) {
  ev.preventDefault();
  var fd = new FormData(form);
  Object.entries(parseUtm()).forEach(function (kv) { fd.append(kv[0], kv[1]); });
  fetch(form.action, { method: 'POST', body: fd })
    .then(function (r) { return r.json(); })
    .then(function (res) {
      if (res.computed_roi_rub != null) {
        amountEl.textContent = formatRub(res.computed_roi_rub);
        openModal();   // показ цифры — ОБЕ ветки (спека 2ter)
      } else {
        // мягкое сообщение «заявка принята, рассчитаем и пришлём»
      }
    })
    .catch(function () { /* мягкая ошибка */ });
});
```

`form.action` = `https://api.aidigitalservice.ru/webhooks/cold-lead`.

- [ ] **Step 3: Verify — локальный E2E через ngrok/локальный backend**

Поднять backend (8001), открыть форму, отправить тестовую заявку без ИНН.
Expected: модалка показывает цифру ROI; в БД появилась `inbound_leads`-строка (`select * from inbound_leads`); `utm_*` записаны.

- [ ] **Step 4: Commit**

```bash
git add frontend/site/form.html frontend/site/assets/form-cold.js
git commit -m "feat(site): холодная форма (поля+UTM+показ ROI из ответа)"
```

---

## Task 13: CORS на `/webhooks/cold-lead`

**Files:**
- Modify: `backend/main.py` (CORSMiddleware для origin сайта)
- Test: `tests/test_cold_lead_cors.py`

**Interfaces:**
- Produces: разрешённый CORS-origin сайта на endpoint cold-lead (грабли `feedback_tilda_traps`).

- [ ] **Step 1: Падающий тест на CORS-заголовок**

```python
# tests/test_cold_lead_cors.py
from fastapi.testclient import TestClient
from backend.main import app


def test_cors_preflight_allows_site_origin():
    client = TestClient(app)
    r = client.options(
        "/webhooks/cold-lead",
        headers={
            "Origin": "https://aidigitalservice.ru",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert r.headers.get("access-control-allow-origin") == "https://aidigitalservice.ru"
```

- [ ] **Step 2: Запустить — FAIL**

Run: `python -m pytest tests/test_cold_lead_cors.py -v`
Expected: FAIL (нет CORS-заголовка).

- [ ] **Step 3: Добавить CORSMiddleware в `backend/main.py`**

```python
from fastapi.middleware.cors import CORSMiddleware

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://aidigitalservice.ru", "https://www.aidigitalservice.ru"],
    allow_methods=["POST", "OPTIONS"],
    allow_headers=["*"],
)
```

(Точный поддомен сайта согласуется в Task 14; список origin поправить под выбранный домен.)

- [ ] **Step 4: Запустить — PASS**

Run: `python -m pytest tests/test_cold_lead_cors.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/main.py tests/test_cold_lead_cors.py
git commit -m "feat(site): CORS для origin сайта на /cold-lead"
```

---

## Task 14: Деплой статики через nginx на VPS (human-in-the-loop, последним)

**Files:**
- Create: `deploy/nginx/<поддомен>.conf` (черновик конфига)
- Read: `deploy/nginx/app.aidigitalservice.ru.conf` (образец), `reference_vps`, `reference_vps_paths`.

> **Human-in-the-loop:** этот шаг — под контролем человека. Конфиг/файлы готовим, но публикацию на VPS (DNS, TLS, перезапуск nginx) выполняет оператор вручную. Ничего не публикуется автоматом.

**Interfaces:**
- Produces: nginx-конфиг публичной статики (без basic-auth) + чек-лист ручного деплоя.

- [ ] **Step 1: Выбрать поддомен**

Согласовать с оператором (например `aidigitalservice.ru` корень или `site.aidigitalservice.ru`). Зафиксировать выбор; синхронизировать с `allow_origins` в Task 13.

- [ ] **Step 2: Черновик nginx-конфига (статика, без auth)**

```nginx
server {
    listen 443 ssl http2;
    server_name <поддомен>;
    ssl_certificate     /etc/letsencrypt/live/<поддомен>/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/<поддомен>/privkey.pem;

    root /var/www/ai-sdr-site;   # сюда кладётся frontend/site/
    index index.html;
    location / { try_files $uri $uri/ =404; }
}
```

- [ ] **Step 3: Чек-лист ручного деплоя (выполняет оператор)**

1. Скопировать `frontend/site/` → `/var/www/ai-sdr-site` на VPS.
2. Выпустить TLS (DNS-01, как в `project_sprint75_done`).
3. Положить конфиг в `/etc/nginx/sites-enabled/`, `nginx -t`, `systemctl reload nginx`.
4. Проверить, что `allow_origins` (Task 13) совпадает с реальным origin.

- [ ] **Step 4: Финальный E2E на проде (после ручного деплоя оператором)**

Открыть сайт по домену, отправить тестовую заявку (без ИНН) → проверить `inbound_leads` в проде + появление во вкладке Streamlit. Затем удалить тестовую запись (как чистили АСОИК).
Expected: заявка долетела, UTM записаны, CORS не блокирует, цифра ROI показана.

- [ ] **Step 5: Commit (только конфиг-черновик)**

```bash
git add deploy/nginx/<поддомен>.conf
git commit -m "chore(site): черновик nginx-конфига статики сайта-витрины"
```

---

## Критерии готовности (Definition of Done)

- **Фаза 1:** вся pytest-сюита зелёная; миграция применяется/откатывается; webhook ветвится A/B; квалификация переносит в `leads`/BRIEFED без отката стадии при коллизии; ниша по ОКВЭД через мост (биективность доказана); ROI считается на бэке (числа = JS); MX fail-open; уведомление вторично.
- **Фаза 2:** сайт открывается, анимации корректны и выключаются при reduced-motion; форма шлёт в `/cold-lead`, показывает ROI из ответа, пишет UTM; CORS настроен; деплой выполнен оператором вручную, прод-E2E пройден, тестовая запись удалена.
