# Niche Routing v10 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Расширить `okved_to_package` keyword-fallback'ом + новый пакет «Авто-Бухгалтер» + логирование решений в таблицу `niche_routing_decisions` + admin-endpoint для статистики.

**Architecture:** `okved_to_package(okved, name, inn=None)` оборачивает чистую функцию `_classify(okved, name) -> (package, path, keyword_matched)`. Чистая функция — для self-test'ов. Обёртка пишет в БД (best-effort, ошибка не валит Pain-Mapper). В Pain-Mapper-runner протаскиваем `lead.name` и `lead.inn` в обёртку. В Tilda и Briefer ничего не правим.

**Tech Stack:** Python 3.11, SQLAlchemy 2.x (Mapped/mapped_column), Alembic, FastAPI, Loguru, PostgreSQL.

**Спека:** [docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md](../specs/2026-05-21-niche-routing-v10-design.md)

---

## Структура файлов

| Файл | Действие | Ответственность |
|---|---|---|
| [backend/agents/pain_mapper/prompts.py](../../../backend/agents/pain_mapper/prompts.py) | Modify | `_classify` (pure) + `okved_to_package` (DB-обёртка); добавить KEYWORD-таблицы и Авто-Бухгалтер в 4 словаря; расширить self-test |
| [backend/agents/pain_mapper/runner.py](../../../backend/agents/pain_mapper/runner.py) | Modify | `VALID_PACKAGES` += `"Авто-Бухгалтер"`; пробросить `name` и `inn` в `okved_to_package` через `_validate_verdict_payload` |
| [backend/db/models.py](../../../backend/db/models.py) | Modify | Новая модель `NicheRoutingDecision` |
| `alembic/versions/20260521_1700_niche_routing_decisions.py` | Create | Миграция таблицы + индексы |
| [backend/api/admin.py](../../../backend/api/admin.py) | Create | `GET /admin/routing-stats` с basic-auth |
| [backend/main.py](../../../backend/main.py) | Modify | Подключить `admin_router` |
| `backend/services/niche_router.py` | Create | Чистый `_classify` + `record_decision()` (отдельный модуль для тестов и переиспользования) |
| `tests/test_niche_router.py` | Create | Pytest-кейсы на `_classify` |
| `tests/__init__.py` | Create | Пустой, чтобы pytest подобрал |
| `pytest.ini` | Create | Минимальный конфиг для запуска |

**Решение по структуре:** Чистая логика выносится из `prompts.py` в новый модуль `backend/services/niche_router.py`. Это правильнее, чем оставлять её в `prompts.py`: (1) функция нужна не только промптам — её зовёт `runner.py` напрямую; (2) `prompts.py` сейчас 567 строк, ещё одна логическая обязанность сделает его монолитом; (3) тесты импортируют чистый модуль, не загружая Loguru/Settings/LLM-router из `prompts.py`. В `prompts.py` оставим тонкую реэкспортную обёртку для backwards-compat (`from backend.services.niche_router import okved_to_package`).

---

## Task 1: Подготовка — создать пустой `backend/services/niche_router.py` и tests/

**Files:**
- Create: `backend/services/niche_router.py`
- Create: `tests/__init__.py`
- Create: `pytest.ini`

- [ ] **Step 1: Создать `backend/services/niche_router.py` (пустой, только модуль-заглушка)**

```python
"""Деpерминированный routing ОКВЭД + название компании → внутренний пакет.

Вынесено из `backend.agents.pain_mapper.prompts` в Sprint 10
(см. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md):
функция нужна не только промптам, и `prompts.py` уже распух.

Публичный API:
- `_classify(okved, name) -> NicheClassification` — pure, для тестов.
- `okved_to_package(okved, name=None, inn=None) -> str` — обёртка с
  записью решения в БД. Возвращает имя пакета. Ошибки записи в БД
  не валят функцию (best-effort telemetry).
"""
from __future__ import annotations
```

- [ ] **Step 2: Создать `tests/__init__.py` (пустой) и `pytest.ini`**

`pytest.ini`:
```ini
[pytest]
testpaths = tests
python_files = test_*.py
python_classes = Test*
python_functions = test_*
addopts = -v
```

- [ ] **Step 3: Убедиться, что pytest запускается (даже без тестов)**

Run: `pytest --collect-only`
Expected: `no tests collected` (без ошибок импорта). Если ошибка — починить до перехода к следующему таску.

- [ ] **Step 4: Commit**

```bash
git add backend/services/niche_router.py tests/__init__.py pytest.ini
git commit -m "chore(niche-router): scaffold module + pytest config"
```

---

## Task 2: TDD — написать тесты для `_classify` (RED)

**Files:**
- Create: `tests/test_niche_router.py`

- [ ] **Step 1: Написать падающие тесты в `tests/test_niche_router.py`**

```python
"""Тесты detеrministicного routing'а ОКВЭД → пакет.

Покрытие — спецификация §3.5 (см. docs/.../2026-05-21-niche-routing-v10-design.md).
"""
import pytest

from backend.services.niche_router import _classify, NicheClassification


# ---- Step 1: EXACT ----

def test_70_22_legal_consulting_goes_to_jurist():
    """ТЕХНОПРОФ (ДПО, без стоп-слов) → Авто-Юрист."""
    result = _classify("70.22", "ООО ДПО УЦ ТЕХНОПРОФ")
    assert result.package == "Авто-Юрист"
    assert result.routing_path == "exact_70_22_legal"


def test_70_22_holding_management_goes_to_services():
    """УРАЛКАЛИЙ-ИНВЕСТ (стоп-слово ИНВЕСТ) → fallback Авто-Сервис."""
    result = _classify("70.22", "ООО УРАЛКАЛИЙ-ИНВЕСТ")
    assert result.package == "Авто-Сервис"
    assert result.routing_path == "exact_70_22_holding"


@pytest.mark.parametrize("name", [
    "ООО АЛЬФА-ХОЛДИНГ",
    "ООО УК ПРИКАМЬЕ",
    "ООО КАПИТАЛ ГРУПП",
    "ООО МЕНЕДЖМЕНТ-ПЛЮС",
])
def test_70_22_all_stopwords(name):
    """Все стоп-слова управляющих компаний → fallback."""
    assert _classify("70.22", name).routing_path == "exact_70_22_holding"


def test_69_20_2_accountant():
    """Бух физлиц 69.20.2 → новая ниша Авто-Бухгалтер."""
    result = _classify("69.20.2", "ИП Лопатина Я.В.")
    assert result.package == "Авто-Бухгалтер"
    assert result.routing_path == "exact_69_20_2"


# ---- Step 2: CLASS ----

@pytest.mark.parametrize("okved,expected", [
    ("69.10", "Авто-Юрист"),
    ("69.20", "Авто-Юрист"),
    ("69.10.1", "Авто-Юрист"),
    ("28.10", "Авто-Пилорама"),
    ("16.29.1", "Авто-Пилорама"),
    ("31.01", "Авто-Пилорама"),
    ("46.41", "Авто-Сейлз"),
    ("46.90", "Авто-Сейлз"),
])
def test_class_routing(okved, expected):
    """Двузначный класс ОКВЭДа → правильный пакет."""
    result = _classify(okved, "ООО ТЕСТ")
    assert result.package == expected
    assert result.routing_path == "class"


# ---- Step 3: KEYWORD (только если 1+2 не сработали) ----

@pytest.mark.parametrize("name,expected_pkg,expected_kw", [
    ("ООО РЕКЛАМНЫЙ ЗАВОД", "Авто-Пилорама", "завод"),
    ("ООО ИТ-ОПТ", "Авто-Сейлз", "опт"),
    ("ООО ЮРИСТЫ ОНЛАЙН", "Авто-Юрист", "юрист"),
    ("ООО НАЛОГ-СЕРВИС", "Авто-Бухгалтер", "налог"),
])
def test_keyword_fires_when_okved_not_in_table(name, expected_pkg, expected_kw):
    """ОКВЭД вне таблицы (73.11) — keyword по имени спасает."""
    result = _classify("73.11", name)
    assert result.package == expected_pkg
    assert result.routing_path == "keyword"
    assert result.keyword_matched == expected_kw


# ---- Step 4: ЗАЩИТНЫЙ КЕЙС — CLASS бьёт KEYWORD ----

def test_class_overrides_keyword_in_name():
    """ОКВЭД 28.41.1 (станки) + имя ЮРИСТ-СТАНКОПРОМ → Пилорама, не Юрист.
    
    Защита от паразитных слов в названиях, когда ОКВЭД явно покрыт таблицей.
    """
    result = _classify("28.41.1", "ООО ЮРИСТ-СТАНКОПРОМ")
    assert result.package == "Авто-Пилорама"
    assert result.routing_path == "class"
    assert result.keyword_matched is None


# ---- Step 5: FALLBACK ----

@pytest.mark.parametrize("okved,name", [
    ("73.11", "ООО РЕКЛАМА-ПЛЮС"),    # реклама, никаких keyword'ов
    ("62.01", "ООО СОФТ-ХАУС"),       # разработка ПО, нет совпадений
    (None, "ООО НЕИЗВЕСТНО"),         # пусто
    ("", "ООО НЕИЗВЕСТНО"),           # пусто
    ("47.11", None),                  # розница без имени
])
def test_fallback_to_services(okved, name):
    """Ничего не подошло → Авто-Сервис."""
    result = _classify(okved, name)
    assert result.package == "Авто-Сервис"
    assert result.routing_path == "fallback"


# ---- Step 6: Регистронезависимость ----

@pytest.mark.parametrize("name", [
    "ооо завод",                    # lowercase
    "ООО ЗАВОД",                    # uppercase
    "ООО «Завод»",                  # mixed + кавычки
    "ООО Тяжмаш-Завод-Сервис",      # внутри слова
])
def test_keyword_case_insensitive(name):
    """casefold() обеспечивает регистронезависимость."""
    result = _classify("73.11", name)
    assert result.package == "Авто-Пилорама"
    assert result.keyword_matched == "завод"
```

- [ ] **Step 2: Запустить — все падают**

Run: `pytest tests/test_niche_router.py -v`
Expected: ImportError на `from backend.services.niche_router import _classify, NicheClassification` — `_classify` ещё не существует. ВСЕ тесты должны зафейлиться (collection error).

- [ ] **Step 3: Commit (RED)**

```bash
git add tests/test_niche_router.py
git commit -m "test(niche-router): спецификация в 23+ кейсах (RED)"
```

---

## Task 3: Реализация `_classify` (GREEN)

**Files:**
- Modify: `backend/services/niche_router.py`

- [ ] **Step 1: Реализовать `NicheClassification` + `_classify`**

Полный файл `backend/services/niche_router.py`:

```python
"""Деpерминированный routing ОКВЭД + название компании → внутренний пакет.

Вынесено из `backend.agents.pain_mapper.prompts` в Sprint 10
(см. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md):
функция нужна не только промптам, и `prompts.py` уже распух.

Публичный API:
- `_classify(okved, name) -> NicheClassification` — pure, для тестов.
- `okved_to_package(okved, name=None, inn=None) -> str` — обёртка с
  записью решения в БД. Возвращает имя пакета. Ошибки записи в БД
  не валят функцию (best-effort telemetry).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from loguru import logger


VALID_PACKAGES = (
    "Авто-Сейлз",
    "Авто-Юрист",
    "Авто-Сервис",
    "Авто-Пилорама",
    "Авто-Бухгалтер",
)


@dataclass(frozen=True)
class NicheClassification:
    """Результат routing'а. routing_path — один из:
    exact_70_22_legal | exact_70_22_holding | exact_69_20_2 |
    class | keyword | fallback.
    """
    package: str
    routing_path: str
    keyword_matched: Optional[str] = None


# Стоп-слова для 70.22: имя содержит — это управляющая компания холдинга,
# не юр-консалтинг. Сравнение по casefold-подстроке.
_HOLDING_STOPWORDS = (
    "инвест", "холдинг", "ук ", " ук", "капитал", "групп", "менеджмент",
)

# Двузначный класс → пакет.
_CLASS_TO_PACKAGE: dict[str, str] = {
    "69": "Авто-Юрист",
    "16": "Авто-Пилорама",
    "25": "Авто-Пилорама",
    "27": "Авто-Пилорама",
    "28": "Авто-Пилорама",
    "29": "Авто-Пилорама",
    "30": "Авто-Пилорама",
    "31": "Авто-Пилорама",
    "46": "Авто-Сейлз",
}

# Keyword'ы в name → пакет. Применяются ТОЛЬКО если EXACT и CLASS не сработали.
_NAME_KEYWORDS: tuple[tuple[str, str], ...] = (
    # Производство
    ("завод", "Авто-Пилорама"),
    ("производство", "Авто-Пилорама"),
    ("комбинат", "Авто-Пилорама"),
    ("фабрика", "Авто-Пилорама"),
    ("лпк", "Авто-Пилорама"),
    ("мпк", "Авто-Пилорама"),
    # Опт
    ("опт", "Авто-Сейлз"),
    ("трейд", "Авто-Сейлз"),
    ("снабжение", "Авто-Сейлз"),
    ("торговая", "Авто-Сейлз"),
    ("снаб", "Авто-Сейлз"),
    # Юр
    ("юрист", "Авто-Юрист"),
    ("юр.", "Авто-Юрист"),
    ("юрбюро", "Авто-Юрист"),
    ("юридическ", "Авто-Юрист"),
    ("адвокат", "Авто-Юрист"),
    ("право", "Авто-Юрист"),
    # Бух
    ("бухгалтер", "Авто-Бухгалтер"),
    ("бухучёт", "Авто-Бухгалтер"),
    ("бухучет", "Авто-Бухгалтер"),
    ("налог", "Авто-Бухгалтер"),
)


def _classify(okved: str | None, name: str | None) -> NicheClassification:
    """Чистая классификация ОКВЭД + имя → пакет/path/matched-keyword.

    Шаги: EXACT (точечные правила) → CLASS (двузначный класс) →
    KEYWORD (по имени) → FALLBACK. См. §3.1 спецификации.
    """
    okved_norm = (okved or "").strip()
    name_cf = (name or "").casefold()

    # --- Step 1: EXACT ---
    prefix_5 = okved_norm[:5]
    if prefix_5 == "70.22":
        if any(sw in name_cf for sw in _HOLDING_STOPWORDS):
            return NicheClassification("Авто-Сервис", "exact_70_22_holding")
        return NicheClassification("Авто-Юрист", "exact_70_22_legal")

    if okved_norm.startswith("69.20.2"):
        return NicheClassification("Авто-Бухгалтер", "exact_69_20_2")

    # --- Step 2: CLASS ---
    okved_class = okved_norm.split(".", 1)[0]
    if okved_class in _CLASS_TO_PACKAGE:
        return NicheClassification(_CLASS_TO_PACKAGE[okved_class], "class")

    # --- Step 3: KEYWORD (только если 1 и 2 не сработали) ---
    if name_cf:
        for keyword, package in _NAME_KEYWORDS:
            if keyword in name_cf:
                return NicheClassification(package, "keyword", keyword_matched=keyword)

    # --- Step 4: FALLBACK ---
    if not okved_norm:
        logger.warning("niche_router: пустой ОКВЭД, name={!r} → Авто-Сервис", name)
    else:
        logger.warning(
            "niche_router: ОКВЭД {!r} не покрыт правилами, name={!r} → Авто-Сервис",
            okved, name,
        )
    return NicheClassification("Авто-Сервис", "fallback")
```

- [ ] **Step 2: Запустить тесты — все зелёные**

Run: `pytest tests/test_niche_router.py -v`
Expected: 23+ кейсов PASS.

Если что-то падает: исправить **в `_classify`** (не в тесте), пока всё не зелёное.

- [ ] **Step 3: Commit (GREEN)**

```bash
git add backend/services/niche_router.py
git commit -m "feat(niche-router): _classify pure logic (GREEN)"
```

---

## Task 4: SQLAlchemy-модель `NicheRoutingDecision`

**Files:**
- Modify: `backend/db/models.py` (добавить в конец, после `SowDraft` или там где модели располагаются)

- [ ] **Step 1: Найти, какие импорты уже есть в `models.py` (Mapped, mapped_column, String, DateTime, Integer)**

Run: `grep -n "from sqlalchemy" backend/db/models.py | head -5`

Expected: импорты `Mapped, mapped_column, String, DateTime, Integer, func` уже на месте (используются в OutreachAttempt). Если чего-то нет — дописать.

- [ ] **Step 2: Добавить модель в конец `backend/db/models.py`**

```python
class NicheRoutingDecision(Base):
    """Журнал решений niche-routing'а — для дообучения правил.

    Sprint 10 (см. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md).
    Каждый вызов `okved_to_package(okved, name, inn=…)` пишет сюда строку.
    `routing_path` — какой шаг сработал (exact/class/keyword/fallback),
    `keyword_matched` — какое слово в name сработало (только для keyword-шага).

    Запись best-effort: ошибка SQL не валит Pain-Mapper, логируется
    через `logger.error`.
    """
    __tablename__ = "niche_routing_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    inn: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    okved_main: Mapped[str | None] = mapped_column(String(20), nullable=True)
    company_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    chosen_package: Mapped[str] = mapped_column(String(50), nullable=False)
    routing_path: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    keyword_matched: Mapped[str | None] = mapped_column(String(50), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<NicheRoutingDecision inn={self.inn} package={self.chosen_package!r} "
            f"path={self.routing_path!r}>"
        )
```

- [ ] **Step 3: Проверить, что импорт не сломан**

Run: `python -c "from backend.db.models import NicheRoutingDecision; print(NicheRoutingDecision.__tablename__)"`
Expected: `niche_routing_decisions`

- [ ] **Step 4: Commit**

```bash
git add backend/db/models.py
git commit -m "feat(db): модель NicheRoutingDecision"
```

---

## Task 5: Alembic-миграция

**Files:**
- Create: `alembic/versions/20260521_1700_niche_routing_decisions.py`

- [ ] **Step 1: Создать файл миграции**

```python
"""sprint 10 niche routing: niche_routing_decisions table

Revision ID: 20260521_1700
Revises: 20260520_0900
Create Date: 2026-05-21 17:00:00 UTC

Sprint 10 — Niche Routing v10. Журнал решений routing'а для дообучения
правил (какие ОКВЭДы вылезают за таблицу, какие keyword'ы срабатывают).
См. docs/superpowers/specs/2026-05-21-niche-routing-v10-design.md.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "20260521_1700"
down_revision: Union[str, None] = "20260520_0900"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "niche_routing_decisions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("inn", sa.String(length=20), nullable=False),
        sa.Column("okved_main", sa.String(length=20), nullable=True),
        sa.Column("company_name", sa.Text(), nullable=True),
        sa.Column("chosen_package", sa.String(length=50), nullable=False),
        sa.Column("routing_path", sa.String(length=50), nullable=False),
        sa.Column("keyword_matched", sa.String(length=50), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index("ix_niche_routing_decisions_inn", "niche_routing_decisions", ["inn"])
    op.create_index(
        "ix_niche_routing_decisions_routing_path",
        "niche_routing_decisions",
        ["routing_path"],
    )
    op.create_index(
        "ix_niche_routing_decisions_created_at",
        "niche_routing_decisions",
        ["created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_niche_routing_decisions_created_at", table_name="niche_routing_decisions")
    op.drop_index("ix_niche_routing_decisions_routing_path", table_name="niche_routing_decisions")
    op.drop_index("ix_niche_routing_decisions_inn", table_name="niche_routing_decisions")
    op.drop_table("niche_routing_decisions")
```

- [ ] **Step 2: Локально применить миграцию (DRY-RUN если нет локальной БД)**

Поскольку локальная БД отключена (memory `project_perm_import_done_20260514`), сейчас прогон только синтаксический:

Run: `python -c "from alembic.config import Config; from alembic import script; cfg = Config('alembic.ini'); s = script.ScriptDirectory.from_config(cfg); list(s.walk_revisions()); print('OK')"`
Expected: `OK` (alembic парсит ревизии без ошибок).

- [ ] **Step 3: Commit**

```bash
git add alembic/versions/20260521_1700_niche_routing_decisions.py
git commit -m "feat(alembic): создать niche_routing_decisions"
```

---

## Task 6: `okved_to_package` — обёртка с записью в БД

**Files:**
- Modify: `backend/services/niche_router.py` (дописать `record_decision` + `okved_to_package`)

- [ ] **Step 1: Дописать в `niche_router.py`**

Добавить в конец файла:

```python
def okved_to_package(
    okved: str | None,
    name: str | None = None,
    inn: str | None = None,
) -> str:
    """ОКВЭД + название компании → пакет (обёртка над `_classify` с телеметрией).

    Поведение:
    - Возвращает только `package` (для совместимости со старым API).
    - Если `inn` передан — пишет полное решение в `niche_routing_decisions`.
      Ошибка записи логируется (`logger.error`), но НЕ валит вызов.
    - Если `inn=None` — это self-test или legacy-вызов, запись пропускаем.
    """
    classification = _classify(okved, name)

    if inn:
        try:
            _record_decision(inn=inn, okved=okved, name=name, c=classification)
        except Exception as exc:  # noqa: BLE001 — telemetry не должна валить routing
            logger.error(
                "niche_router: не записал routing-decision для {} ({}): {!r}",
                inn, okved, exc,
            )

    return classification.package


def _record_decision(
    inn: str,
    okved: str | None,
    name: str | None,
    c: NicheClassification,
) -> None:
    """Insert одной строки в `niche_routing_decisions`. Изолирован для тестов."""
    from backend.db.models import NicheRoutingDecision
    from backend.db.session import SessionLocal

    with SessionLocal() as session:
        session.add(
            NicheRoutingDecision(
                inn=inn,
                okved_main=okved,
                company_name=name,
                chosen_package=c.package,
                routing_path=c.routing_path,
                keyword_matched=c.keyword_matched,
            )
        )
        session.commit()
```

- [ ] **Step 2: Добавить тест на best-effort поведение**

В `tests/test_niche_router.py` добавить в конец:

```python
def test_okved_to_package_returns_package_string(monkeypatch):
    """okved_to_package — тонкая обёртка над _classify, возвращает только пакет."""
    from backend.services import niche_router
    monkeypatch.setattr(niche_router, "_record_decision", lambda **kwargs: None)
    assert niche_router.okved_to_package("70.22", "ООО УРАЛКАЛИЙ-ИНВЕСТ", inn="123") == "Авто-Сервис"
    assert niche_router.okved_to_package("28.41.1", "ООО ЗАВОД АСОИК", inn="456") == "Авто-Пилорама"


def test_okved_to_package_swallows_db_errors(monkeypatch, caplog):
    """Ошибка записи в БД не должна валить функцию."""
    from backend.services import niche_router

    def fail(**kwargs):
        raise RuntimeError("DB connection lost")

    monkeypatch.setattr(niche_router, "_record_decision", fail)
    # Не должно поднять — должно вернуть пакет.
    result = niche_router.okved_to_package("70.22", "ООО АЛЬФА", inn="999")
    assert result == "Авто-Юрист"


def test_okved_to_package_no_inn_skips_db(monkeypatch):
    """Без inn — запись в БД не вызывается (self-test / legacy)."""
    from backend.services import niche_router
    calls = []
    monkeypatch.setattr(niche_router, "_record_decision",
                        lambda **kw: calls.append(kw))
    niche_router.okved_to_package("70.22", "ООО АЛЬФА")  # без inn
    assert calls == []
```

- [ ] **Step 3: Запустить — все зелёные**

Run: `pytest tests/test_niche_router.py -v`
Expected: 26+ кейсов PASS.

- [ ] **Step 4: Commit**

```bash
git add backend/services/niche_router.py tests/test_niche_router.py
git commit -m "feat(niche-router): okved_to_package с DB-телеметрией (best-effort)"
```

---

## Task 7: Pain-Mapper — переключить на новый модуль + проброс name/inn

**Files:**
- Modify: `backend/agents/pain_mapper/prompts.py`
- Modify: `backend/agents/pain_mapper/runner.py`

- [ ] **Step 1: В `prompts.py` — заменить локальные таблицы/функцию на импорт**

Удалить блок `_OKVED_CLASS_TO_PACKAGE`, `_OKVED_EXACT_TO_PACKAGE`, `okved_to_package`, `_resolve_niche`, `_self_test_okved_to_package` целиком (строки ~284-563).

Вместо них вставить:

```python
# Routing вынесен в backend.services.niche_router (Sprint 10).
# Re-export для backwards-compat: код, импортирующий okved_to_package
# из этого модуля, продолжает работать.
from backend.services.niche_router import okved_to_package, _classify  # noqa: E402, F401


def _resolve_niche(okved_main: str | None, name: str | None = None) -> str:
    """Тонкая обёртка для удобства промпт-логики. Теперь учитывает name
    (важно для 70.22 disambiguation).
    """
    return okved_to_package(okved_main, name)
```

Удалить блок `if __name__ == "__main__": _self_test_okved_to_package()` — тесты теперь в pytest.

- [ ] **Step 2: В `prompts.py:build_user_prompt` — пробросить `name` в `_resolve_niche`**

Найти строку `niche = _resolve_niche(okved_main)` и заменить на:

```python
niche = _resolve_niche(okved_main, name)
```

Также добавить «Авто-Бухгалтер» в 4 словаря. В `NICHE_INTRO`:

```python
NICHE_INTRO = {
    "Авто-Пилорама": "я помогаю производственным компаниям внедрять системы учёта материалов и планирования",
    "Авто-Юрист": "я помогаю юридическим и консалтинговым компаниям внедрять AI-ассистентов для документооборота",
    "Авто-Сейлз": "я помогаю оптовым и снабженческим компаниям внедрять систему квалификации входящих и подготовки КП",
    "Авто-Сервис": "я помогаю сервисным компаниям внедрять систему записи клиентов и автоматических статусов",
    "Авто-Бухгалтер": "я помогаю бухгалтерам и налоговым консультантам внедрять AI-ассистентов для работы с клиентами и отчётностью",
}
```

В `PACKAGE_TO_TYPE`:
```python
PACKAGE_TO_TYPE = {
    "Авто-Пилорама": "manufacturing",
    "Авто-Юрист": "legal",
    "Авто-Сейлз": "wholesale",
    "Авто-Сервис": "services",
    "Авто-Бухгалтер": "accountant",
}
```

В `NICHE_PAIN_HINT`:
```python
    "Авто-Бухгалтер": (
        "у бухгалтеров и налоговых консультантов основная нагрузка — это собрать "
        "первичку у клиента и не пропустить срок сдачи отчёта: полдня в неделю "
        "уходит на напоминания в WhatsApp каждому клиенту в отдельности, а один "
        "пропущенный срок — это штраф клиенту и риск его потерять"
    ),
```

В `NICHE_PRODUCT_DESC`:
```python
    "Авто-Бухгалтер": (
        "мы внедряем AI-ассистента, который сам напоминает клиентам про сроки, "
        "собирает у них первичку через бот и складывает в одну папку — чтобы "
        "вы не были диспетчером, а занимались собственно бухгалтерией"
    ),
```

В `_system_prompt` — расширить enum `package` в JSON-схеме:
```python
  "package": "Авто-Сейлз" | "Авто-Юрист" | "Авто-Сервис" | "Авто-Пилорама" | "Авто-Бухгалтер" | null,
```

- [ ] **Step 3: В `runner.py` — добавить пакет в VALID_PACKAGES и пробросить name/inn**

Найти строку:
```python
VALID_PACKAGES = ("Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама")
```
Заменить на:
```python
VALID_PACKAGES = (
    "Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама", "Авто-Бухгалтер",
)
```

Найти сигнатуру `_validate_verdict_payload`:
```python
def _validate_verdict_payload(
    payload: dict[str, Any], inn: str, okved_main: str | None,
) -> dict[str, Any]:
```
Заменить на:
```python
def _validate_verdict_payload(
    payload: dict[str, Any], inn: str, okved_main: str | None,
    name: str | None = None,
) -> dict[str, Any]:
```

В теле функции — заменить:
```python
    package = okved_to_package(okved_main)
```
на:
```python
    package = okved_to_package(okved_main, name, inn=inn)
```

Найти вызов:
```python
clean = _validate_verdict_payload(parsed, inn, snapshot["okved_main"])
```
Заменить на:
```python
clean = _validate_verdict_payload(parsed, inn, snapshot["okved_main"], snapshot["name"])
```

- [ ] **Step 4: Прогнать pytest снова + smoke-импорт runner.py**

Run: `pytest tests/test_niche_router.py -v && python -c "from backend.agents.pain_mapper.runner import VALID_PACKAGES; print(VALID_PACKAGES)"`
Expected: тесты PASS + `('Авто-Сейлз', 'Авто-Юрист', 'Авто-Сервис', 'Авто-Пилорама', 'Авто-Бухгалтер')`

- [ ] **Step 5: Bump `PAIN_MAPPER_VERSION` в `runner.py`**

```python
PAIN_MAPPER_VERSION = "v10.0"
```

Причина (см. memory `feedback_pitch_greeting`): bump при любой правке промпта.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/pain_mapper/prompts.py backend/agents/pain_mapper/runner.py
git commit -m "feat(pain-mapper): v10 — keyword routing, Авто-Бухгалтер, проброс name"
```

---

## Task 8: Admin endpoint `GET /admin/routing-stats`

**Files:**
- Create: `backend/api/admin.py`
- Modify: `backend/main.py`

- [ ] **Step 1: Узнать, какой basic-auth уже используется**

Run: `grep -rn "HTTPBasic\|basic_auth\|HTTPAuthorizationCredentials" backend/api/ backend/core/ 2>/dev/null | head -10`

Expected: либо найти существующий депенд (использовать), либо ничего — тогда написать свой.

- [ ] **Step 2: Создать `backend/api/admin.py`**

Вариант 1 — если существующий basic-auth найден, импортировать его. Вариант 2 (по умолчанию) — написать минимальный:

```python
"""Admin-эндпоинты — статистика niche-routing'а и пр.

Защищены basic-auth: `settings.streamlit_basic_auth_user` /
`settings.streamlit_basic_auth_pass` (те же креды, что и у Streamlit
на app.aidigitalservice.ru, см. memory project_sprint75_done_20260519).
"""
from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from sqlalchemy import desc, func, select

from backend.core.settings import settings
from backend.db.models import NicheRoutingDecision
from backend.db.session import SessionLocal

router = APIRouter(prefix="/admin", tags=["admin"])
_basic = HTTPBasic()


def _require_admin(credentials: Annotated[HTTPBasicCredentials, Depends(_basic)]) -> None:
    expected_user = settings.streamlit_basic_auth_user
    expected_pass = settings.streamlit_basic_auth_pass
    ok = (
        secrets.compare_digest(credentials.username, expected_user)
        and secrets.compare_digest(credentials.password, expected_pass)
    )
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin credentials",
            headers={"WWW-Authenticate": "Basic"},
        )


@router.get("/routing-stats")
def routing_stats(_: Annotated[None, Depends(_require_admin)]):
    """Сводка решений niche-routing'а.

    Returns:
        by_path: счётчик по routing_path.
        by_package: счётчик по chosen_package.
        keywords_used: счётчик по keyword_matched (только из шага keyword).
        recent_fallbacks: последние 50 fallback-решений.
    """
    with SessionLocal() as session:
        by_path = dict(
            session.execute(
                select(NicheRoutingDecision.routing_path, func.count())
                .group_by(NicheRoutingDecision.routing_path)
            ).all()
        )
        by_package = dict(
            session.execute(
                select(NicheRoutingDecision.chosen_package, func.count())
                .group_by(NicheRoutingDecision.chosen_package)
            ).all()
        )
        keywords_used = dict(
            session.execute(
                select(NicheRoutingDecision.keyword_matched, func.count())
                .where(NicheRoutingDecision.routing_path == "keyword")
                .group_by(NicheRoutingDecision.keyword_matched)
            ).all()
        )
        recent_fallbacks = [
            {
                "inn": r.inn,
                "okved_main": r.okved_main,
                "company_name": r.company_name,
                "created_at": r.created_at.isoformat(),
            }
            for r in session.execute(
                select(NicheRoutingDecision)
                .where(NicheRoutingDecision.routing_path == "fallback")
                .order_by(desc(NicheRoutingDecision.created_at))
                .limit(50)
            ).scalars().all()
        ]

    return {
        "by_path": by_path,
        "by_package": by_package,
        "keywords_used": keywords_used,
        "recent_fallbacks": recent_fallbacks,
    }
```

- [ ] **Step 3: Проверить, что в `settings.py` есть `streamlit_basic_auth_user/pass`**

Run: `grep -n "streamlit_basic_auth\|basic_auth" backend/core/settings.py`

Expected: 2 поля найдены. Если нет — добавить с дефолтами из переменных окружения. **СТОП и спросить**, если их нет.

- [ ] **Step 4: Подключить роутер в `backend/main.py`**

После `from backend.api.webhooks import router as webhooks_router` добавить:
```python
from backend.api.admin import router as admin_router
```

После `app.include_router(webhooks_router)` добавить:
```python
app.include_router(admin_router)
```

- [ ] **Step 5: Smoke-импорт**

Run: `python -c "from backend.main import app; print([r.path for r in app.routes if '/admin' in str(r.path)])"`
Expected: `['/admin/routing-stats']`

- [ ] **Step 6: Commit**

```bash
git add backend/api/admin.py backend/main.py
git commit -m "feat(api): GET /admin/routing-stats (basic-auth)"
```

---

## Task 9: Локальный smoke + push

- [ ] **Step 1: Полный прогон тестов**

Run: `pytest tests/ -v`
Expected: все зелёные.

- [ ] **Step 2: Импорт всего бэка**

Run: `python -c "from backend.main import app; print('routes:', len(list(app.routes)))"`
Expected: число > 10, без ошибок.

- [ ] **Step 3: Запустить локальный backend на 8001 (как в memory `project_local_env`)**

```bash
uvicorn backend.main:app --host 0.0.0.0 --port 8001 --reload &
sleep 3
curl -s http://localhost:8001/health
curl -s -u "admin:<пароль из .env>" http://localhost:8001/admin/routing-stats
```
Expected: `{"status":"healthy",...}` и `{"by_path":{},"by_package":{},...}` (пустые, БД ещё не получала записей).

Остановить: `kill %1`.

- [ ] **Step 4: Push**

```bash
git push origin main
```

---

## Task 10: Деплой на VPS + проверка

- [ ] **Step 1: SSH и pull**

```bash
ssh aidigitalservice "cd /opt/ai-sdr && git pull"
```

- [ ] **Step 2: Применить миграцию**

```bash
ssh aidigitalservice "cd /opt/ai-sdr && docker compose exec backend alembic upgrade head"
```
Expected: `Running upgrade 20260520_0900 -> 20260521_1700, sprint 10 niche routing...`

- [ ] **Step 3: Пересобрать backend-образ и поднять**

```bash
ssh aidigitalservice "cd /opt/ai-sdr && docker compose build backend && docker compose up -d backend"
```

- [ ] **Step 4: Smoke на проде**

```bash
curl -s https://api.aidigitalservice.ru/health
curl -s -u "admin:<pass>" https://api.aidigitalservice.ru/admin/routing-stats | python -m json.tool
```
Expected: health OK, routing-stats возвращает JSON со всеми пустыми полями.

- [ ] **Step 5: Сгенерировать pitch на УРАЛКАЛИЙ-ИНВЕСТ через Streamlit**

Открыть https://app.aidigitalservice.ru, найти ИНН 5919030339, нажать «🤖 Сгенерировать pitch». Дождаться завершения. Проверить:
1. В письме нет упоминания «договоров» (это Авто-Сервис теперь — про админа/репутацию).
2. В `/admin/routing-stats` появилась запись с `routing_path=exact_70_22_holding`.

- [ ] **Step 6: Сгенерировать pitch на ИП Лопатина**

ИНН 590610870077 → «Сгенерировать pitch». Проверить:
1. Письмо про напоминания клиентам и сроки сдачи отчётности.
2. В `/admin/routing-stats` появилась запись с `routing_path=exact_69_20_2`, `chosen_package=Авто-Бухгалтер`.

- [ ] **Step 7: Запустить batch на оставшиеся 32 пермских `discovered`-лида**

```bash
ssh aidigitalservice "cd /opt/ai-sdr && docker compose exec backend python -m scripts.batch_pitches --stage discovered --region 5900000000000 --limit 32"
```

(точная команда — посмотреть в `scripts/` директории; см. memory `project_next_session_briefing`)

- [ ] **Step 8: Проверить статистику и зафиксировать в memory**

Через сутки:
```bash
curl -s -u "admin:<pass>" https://api.aidigitalservice.ru/admin/routing-stats | python -m json.tool
```
Записать в auto memory новую запись: `project_sprint10_niche_routing_v10_done_20260521.md`.

---

## Self-Review (заполняется после написания плана)

**Spec coverage:**
- §3.1 (иерархия EXACT/CLASS/KEYWORD/FALLBACK) → Task 2-3 (тесты + код)
- §3.2 (Авто-Бухгалтер) → Task 7 (4 словаря + VALID_PACKAGES)
- §3.3 (таблица + best-effort writer) → Task 4-6 (модель, миграция, обёртка)
- §3.4 (admin endpoint) → Task 8
- §3.5 (self-test + pytest) → Task 2 (pytest), Task 7 (удаление старого self-test)
- §3.6 (что не затрагиваем — Tilda/Briefer) → Task 7 без правок Briefer
- §6 (Roll-out) → Task 9-10
- §7 (откат) → миграция в Task 5 имеет downgrade()

Все требования покрыты.

**Placeholder scan:** нет TBD / TODO / «implement later». «Точная команда — посмотреть в scripts/» в Task 10 step 7 — приемлемо: это ручной шаг для оператора, batch-скрипт уже существует (см. memory), точное имя не критично для плана.

**Type consistency:** `NicheClassification(package, routing_path, keyword_matched)` — везде одинаково. `okved_to_package(okved, name=None, inn=None)` — одна сигнатура.

**Возможные риски:**
1. Если в `settings.py` нет `streamlit_basic_auth_user/pass` — Task 8 Step 3 явно требует стопа и вопроса.
2. Batch-скрипт в Task 10 step 7 — может потребовать другой команды; оператор разберётся по `ls scripts/`.
