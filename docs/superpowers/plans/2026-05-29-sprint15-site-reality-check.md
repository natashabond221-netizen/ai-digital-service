# Sprint 15 — Site Reality Check + Network Detection — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Закрыть две стратегические дыры воронки (ОКВЭД врёт + филиалы сетей) через новый агент Site Reality Check на Perplexity Sonar, новую стадию `REALITY_CHECK_FAILED`, и Pain-Mapper v9.8 с асимметричным «мостиком к ЛПР» для филиалов.

**Architecture:** Новый агент `backend/agents/site_reality/` дёргает Perplexity Sonar (тот же клиент что в [contact_finder](backend/agents/hunter/contact_finder.py)) после `contact_finder`. Финальную стадию выбирает чистая функция `final_stage_decision(contact_result, reality_result)` в hunter/runner. `enrichment.site_reality` JSONB-блок передаётся в Pain-Mapper v9.8 как новый контекст промпта. Kill-switch на уровне hunter runner. Fail-soft везде.

**Tech Stack:** Python 3.11+, async, Pydantic, SQLAlchemy/Alembic, pytest-asyncio. LLM: `perplexity/sonar` через OpenRouter (`backend.core.llm_router._call_openrouter`).

**Spec:** [docs/superpowers/specs/2026-05-29-sprint15-site-reality-check-design.md](../specs/2026-05-29-sprint15-site-reality-check-design.md)

---

## File Structure

**Создаём:**
- `backend/agents/site_reality/__init__.py` — экспорты + числовые константы
- `backend/agents/site_reality/models.py` — `SiteRealityResult`, Pydantic `_RealityRaw`
- `backend/agents/site_reality/niche_descriptions.py` — `NICHE_DESCRIPTIONS: dict[str, str]`
- `backend/agents/site_reality/prompts.py` — `SITE_REALITY_PROMPT_VERSION`, `build_prompt(...)`
- `backend/agents/site_reality/parser.py` — `parse_response(raw: str) -> SiteRealityResult | None`
- `backend/agents/site_reality/runner.py` — `check_site_reality(...)` (async)
- `alembic/versions/20260529_1000_sprint15_reality_check_failed.py` — миграция enum
- `scripts/dryrun_site_reality.py` — CLI dry-run на одном ИНН
- `tests/test_site_reality_models.py`
- `tests/test_site_reality_niche_descriptions.py`
- `tests/test_site_reality_prompt.py`
- `tests/test_site_reality_parser.py`
- `tests/test_site_reality_runner.py`
- `tests/test_final_stage_decision.py`
- `tests/test_pain_mapper_v98_branch.py`
- `tests/test_site_reality_regression.py`

**Меняем:**
- `backend/db/models.py:42-50` — добавить `REALITY_CHECK_FAILED = "reality_check_failed"` в `LeadStage`
- `backend/core/settings.py` — три новых поля
- `backend/agents/hunter/runner.py` — `HunterStats` (новые счётчики), `final_stage_decision`, врезка вызова Reality Check в `_process_one`
- `backend/agents/pain_mapper/prompts.py` — bump до v9.8, новый blok site_reality в `build_user_prompt`, branch-ветка
- `backend/agents/pain_mapper/runner.py` — чтение `site_reality` из enrichment, проброс в `build_user_prompt`
- `frontend/streamlit_app.py` (или где сейчас Inbox) — новая вкладка `reality_check_failed`, блок «Site Reality Check» в карточке

---

## Task 1: Миграция — стадия `reality_check_failed`

**Files:**
- Create: `alembic/versions/20260529_1000_sprint15_reality_check_failed.py`
- Modify: `backend/db/models.py:42-50` (добавить enum-значение)

- [ ] **Step 1: Добавить значение в LeadStage**

Modify `backend/db/models.py` — добавить новую строку в class LeadStage (там где сейчас `LOW_CONTACT_QUALITY`):

```python
class LeadStage(str, Enum):
    DISCOVERED = "discovered"
    BRIEFED = "briefed"
    SOW_GENERATED = "sow_generated"
    REPLIED_HOT = "replied_hot"
    REPLIED_COLD = "replied_cold"
    DROPPED = "dropped"
    LOW_CONTACT_QUALITY = "low_contact_quality"
    REALITY_CHECK_FAILED = "reality_check_failed"  # Sprint 15: сайт не соответствует нише
```

(Не копируй существующие значения как есть — сохрани реальный порядок из файла. Цель — добавить одну строку.)

- [ ] **Step 2: Создать миграцию по образцу Sprint 14**

Reference: [alembic/versions/20260528_1000_sprint14_low_contact_quality.py](../../../alembic/versions/20260528_1000_sprint14_low_contact_quality.py)

Create `alembic/versions/20260529_1000_sprint15_reality_check_failed.py`:

```python
"""Sprint 15: stadiya reality_check_failed v lead_stage enum.

Karantin dlya lidov gde sayt ne sootvetstvuet niche-presetu kampanii.
ALTER TYPE ADD VALUE trebuyet autocommit_block (vne tranzaktsii).
"""
from alembic import op

revision = "sprint15_reality_check_failed"
down_revision = "sprint14_low_contact_quality"  # узнай реальный down_revision из предыдущей миграции
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'reality_check_failed'")


def downgrade() -> None:
    # Postgres ne umeet DROP VALUE iz enum. Pri otkate -- vruchnuyu cherez
    # peresozdanie tipa. Esli v BD est' lidy v reality_check_failed --
    # snachala promote ikh (POST /leads/{inn}/promote), inache migratsiya
    # upadyot. Eto pravil'noe povedenie.
    raise NotImplementedError(
        "downgrade trebuet peresozdaniya enum, sm. dokumentatsiyu Postgres"
    )
```

Перед коммитом проверь актуальный `down_revision` командой:

```bash
grep "^revision\b" alembic/versions/20260528_1000_sprint14_low_contact_quality.py
```

Подставь его значение в `down_revision`.

- [ ] **Step 3: Применить миграцию локально**

Run: `alembic upgrade head`

Expected: одна строка `Running upgrade ... -> sprint15_reality_check_failed, Sprint 15: stadiya reality_check_failed v lead_stage enum`

Run: `psql $DATABASE_URL -c "SELECT unnest(enum_range(NULL::lead_stage))"` (или эквивалент через Python:

```bash
python -c "from sqlalchemy import create_engine, text; from backend.core.settings import settings; e = create_engine(settings.database_url); print([r[0] for r in e.connect().execute(text(\"SELECT unnest(enum_range(NULL::lead_stage))\"))])"
```

Expected: в списке есть `reality_check_failed`.

- [ ] **Step 4: Commit**

```bash
git add backend/db/models.py alembic/versions/20260529_1000_sprint15_reality_check_failed.py
git commit -m "feat(sprint15): migratsiya - stadiya reality_check_failed v lead_stage enum"
```

---

## Task 2: `SiteRealityResult` dataclass + Pydantic raw-модель

**Files:**
- Create: `backend/agents/site_reality/__init__.py`
- Create: `backend/agents/site_reality/models.py`
- Create: `tests/test_site_reality_models.py`

- [ ] **Step 1: Написать падающий тест**

Create `tests/test_site_reality_models.py`:

```python
"""Sprint 15: kontrakt SiteRealityResult i Pydantic-raw."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.agents.site_reality.models import (
    SiteRealityResult,
    _RealityRaw,
)


def test_site_reality_result_to_enrichment_dict_happy_path() -> None:
    res = SiteRealityResult(
        inn="7707083893",
        site_summary="Юридические услуги для бизнеса в Москве",
        network_type="hq",
        is_matched=True,
        confidence=0.85,
        branch_of_name=None,
        evidence=["Юр. сопровождение бизнеса"],
        skip_reason=None,
        elapsed_ms=1234,
        prompt_version="v1.0",
    )
    d = res.to_enrichment_dict()
    assert d["site_summary"].startswith("Юридические")
    assert d["network_type"] == "hq"
    assert d["is_matched"] is True
    assert d["confidence"] == 0.85
    assert d["evidence"] == ["Юр. сопровождение бизнеса"]
    assert d["skip_reason"] is None
    assert d["prompt_version"] == "v1.0"
    # inn ne idyot v enrichment-blok (on uzhe v Lead.inn)
    assert "inn" not in d


def test_site_reality_result_skipped_no_website() -> None:
    res = SiteRealityResult(
        inn="7707083893",
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason="no_website",
        elapsed_ms=0,
        prompt_version="v1.0",
    )
    d = res.to_enrichment_dict()
    assert d["skip_reason"] == "no_website"
    assert d["site_summary"] is None
    assert d["evidence"] == []


def test_reality_raw_accepts_valid_json() -> None:
    raw = _RealityRaw.model_validate(
        {
            "site_summary": "Юристы и адвокаты в Москве",
            "network_type": "hq",
            "branch_of_name": None,
            "is_matched": True,
            "confidence": 0.9,
            "evidence": ["Цитата с сайта"],
        }
    )
    assert raw.network_type == "hq"
    assert raw.confidence == 0.9


def test_reality_raw_rejects_invalid_network_type() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "branch_office",  # ne v enume
                "is_matched": False,
                "confidence": 0.5,
            }
        )


def test_reality_raw_rejects_confidence_out_of_range() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "hq",
                "is_matched": True,
                "confidence": 1.5,
            }
        )


def test_reality_raw_caps_evidence_to_three() -> None:
    with pytest.raises(ValidationError):
        _RealityRaw.model_validate(
            {
                "site_summary": "X" * 50,
                "network_type": "hq",
                "is_matched": True,
                "confidence": 0.8,
                "evidence": ["a", "b", "c", "d"],
            }
        )
```

- [ ] **Step 2: Запустить — должен упасть на импорте**

Run: `pytest tests/test_site_reality_models.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.agents.site_reality'`.

- [ ] **Step 3: Создать пакет и модели**

Create `backend/agents/site_reality/__init__.py`:

```python
"""Sprint 15: Site Reality Check Agent.

Proveryaet sootvetstvie deyatel'nosti sayta niche-presetu kampanii cherez
Perplexity Sonar. Vyzyvaetsya iz hunter/runner posle contact_finder.

Eksporty -- tol'ko publichnye nazvaniya.
"""
from backend.agents.site_reality.models import SiteRealityResult
from backend.agents.site_reality.runner import check_site_reality

CONFIDENCE_THRESHOLD = 0.7
MIN_SUMMARY_LEN = 30

__all__ = [
    "SiteRealityResult",
    "check_site_reality",
    "CONFIDENCE_THRESHOLD",
    "MIN_SUMMARY_LEN",
]
```

Create `backend/agents/site_reality/models.py`:

```python
"""Kontrakt SiteRealityResult + Pydantic-validatsiya syrogo otveta LLM."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field


@dataclass
class SiteRealityResult:
    """Itog raboty Site Reality Check Agent'a dlya odnogo lida.

    Polya zapisyvayutsya v Lead.enrichment["site_reality"] cherez
    to_enrichment_dict(). Pole inn -- tol'ko dlya logov, v enrichment
    ne idyot (uzhe est' v Lead.inn).

    is_matched=None -- tekhnicheskiy "neizvestno" (skip ili fail-soft).
    Vmeste s is_matched=None ZAPOLNYAETSYA skip_reason, chtoby
    final_stage_decision korrektno otrabotal pravilo #4 (DISCOVERED).
    """

    inn: str
    site_summary: str | None
    network_type: str | None  # "hq" | "branch" | "independent" | None
    is_matched: bool | None
    confidence: float  # 0.0..1.0
    branch_of_name: str | None
    evidence: list[str]
    skip_reason: str | None  # None pri uspekhe
    elapsed_ms: int
    prompt_version: str

    def to_enrichment_dict(self) -> dict[str, Any]:
        return {
            "site_summary": self.site_summary,
            "network_type": self.network_type,
            "is_matched": self.is_matched,
            "confidence": self.confidence,
            "branch_of_name": self.branch_of_name,
            "evidence": list(self.evidence),
            "skip_reason": self.skip_reason,
            "elapsed_ms": self.elapsed_ms,
            "prompt_version": self.prompt_version,
        }


class _RealityRaw(BaseModel):
    """Syroy otvet Perplexity (do post-validatsii v parser.py).

    Pydantic gwarantiruet tipy, diapazon confidence i enum network_type.
    Pole branch_of_name optional (None pri network_type != "branch").
    """

    site_summary: str
    network_type: Literal["hq", "branch", "independent"]
    branch_of_name: str | None = None
    is_matched: bool
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list, max_length=3)
```

**Важно:** `runner.py` ещё не существует — поэтому импорт в `__init__.py` упадёт. Это нормально, исправится в Task 5. Пока для запуска тестов models — закомментируй строку `from backend.agents.site_reality.runner import check_site_reality` в `__init__.py`, мы её раскомментируем в Task 5.

- [ ] **Step 4: Запустить тесты — должны пройти**

Run: `pytest tests/test_site_reality_models.py -v`
Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/site_reality/__init__.py backend/agents/site_reality/models.py tests/test_site_reality_models.py
git commit -m "feat(sprint15): SiteRealityResult dataclass + Pydantic _RealityRaw"
```

---

## Task 3: `niche_descriptions.py`

**Files:**
- Create: `backend/agents/site_reality/niche_descriptions.py`
- Create: `tests/test_site_reality_niche_descriptions.py`

Контекст: niche-пресеты у нас в [backend/agents/hunter/niche_presets.py](../../../backend/agents/hunter/niche_presets.py). Прочитай его и подбери 4-5 идентификаторов пресетов (legal, manufacturing, wholesale, services, accountant). Для каждого — короткое описание ниши на русском, которое идёт в промпт Perplexity.

- [ ] **Step 1: Написать падающий тест**

Create `tests/test_site_reality_niche_descriptions.py`:

```python
"""Sprint 15: niche_descriptions -- istochnik istiny dlya promtpa Reality Check."""
from __future__ import annotations

import pytest

from backend.agents.site_reality.niche_descriptions import NICHE_DESCRIPTIONS


def test_niche_descriptions_contains_4_canonical_presets() -> None:
    """Esli kakoy-to preset propal -- promtp Reality Check sloman."""
    expected = {"legal", "manufacturing", "wholesale", "services"}
    assert expected <= set(NICHE_DESCRIPTIONS.keys())


def test_niche_descriptions_are_non_empty_russian() -> None:
    for niche, descr in NICHE_DESCRIPTIONS.items():
        assert len(descr) >= 40, f"opisanie '{niche}' slishkom korotkoe"
        # Prostoy chek na kirillitsu (ne ASCII-only)
        assert any("а" <= ch <= "я" or ch == "ё" for ch in descr.lower()), (
            f"opisanie '{niche}' ne na russkom"
        )


@pytest.mark.parametrize("niche", ["legal", "manufacturing", "wholesale", "services"])
def test_each_niche_mentions_target_audience(niche: str) -> None:
    descr = NICHE_DESCRIPTIONS[niche]
    # Promtp Perplexity dolzhen yasno ponyat', kakaya kompaniya nas interesuet.
    # Proverka cherez klyuchevye slova po nishe.
    keywords = {
        "legal": ["юр", "право", "адвокат", "договор"],
        "manufacturing": ["производ", "цех", "матери", "склад"],
        "wholesale": ["опт", "снабжен", "поставщик", "торгов"],
        "services": ["сервис", "услуг", "обслуж", "клиент"],
    }
    found = any(kw in descr.lower() for kw in keywords[niche])
    assert found, f"v opisanii '{niche}' net ni odnogo iz {keywords[niche]}"
```

- [ ] **Step 2: Запустить — должен упасть**

Run: `pytest tests/test_site_reality_niche_descriptions.py -v`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Реализовать**

Create `backend/agents/site_reality/niche_descriptions.py`:

```python
"""Russkoyazychnye opisaniya niche-presetov dlya promtpa Reality Check.

Klyuchi -- identifikatory presetov (sm. backend.agents.hunter.niche_presets).
Znacheniya peredayutsya v promtp Perplexity, chtoby model' ponyala, s chem
sravnivat' deyatel'nost' sayta.

Pri dobavlenii novogo presetа v Hunter -- ne zabud' dobavit' opisanie syuda.
Inache Reality Check budet padat' pri vyzove dlya etogo niche.
"""
from __future__ import annotations

NICHE_DESCRIPTIONS: dict[str, str] = {
    "legal": (
        "Юридические и консалтинговые компании, оказывающие правовые услуги "
        "бизнесу: договорное право, споры с ФНС, регистрация и сопровождение "
        "юр.лиц, представительство в судах."
    ),
    "manufacturing": (
        "Производственные компании: цеха, склады материалов, выпуск изделий "
        "по заказу или серийно. Признаки — учёт остатков, планирование сроков, "
        "работа с подрядчиками."
    ),
    "wholesale": (
        "Оптовые поставщики и снабжающие организации: оптовая торговля "
        "товарами и материалами для юрлиц, входящие заявки и КП, работа "
        "со складом и логистикой."
    ),
    "services": (
        "Сервисные компании, обслуживающие розничных или корпоративных клиентов: "
        "запись, приём заявок, статусы заказов. Сюда входят автосервисы, "
        "клиентские службы, локальные сети услуг."
    ),
}
```

(Если в `niche_presets.py` есть ещё пресет `accountant` — добавь по аналогии.)

- [ ] **Step 4: Запустить тесты**

Run: `pytest tests/test_site_reality_niche_descriptions.py -v`
Expected: 6 passed (4 параметризации + 2 базовых).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/site_reality/niche_descriptions.py tests/test_site_reality_niche_descriptions.py
git commit -m "feat(sprint15): niche_descriptions dlya Reality Check promtpa"
```

---

## Task 4: Промпт + версионирование

**Files:**
- Create: `backend/agents/site_reality/prompts.py`
- Create: `tests/test_site_reality_prompt.py`

- [ ] **Step 1: Написать падающий тест**

Create `tests/test_site_reality_prompt.py`:

```python
"""Sprint 15: sborka promtpa Site Reality Check."""
from __future__ import annotations

import pytest

from backend.agents.site_reality.prompts import (
    SITE_REALITY_PROMPT_VERSION,
    build_prompt,
)


def test_prompt_version_is_semver_like() -> None:
    assert SITE_REALITY_PROMPT_VERSION.startswith("v")
    assert len(SITE_REALITY_PROMPT_VERSION) >= 3


def test_build_prompt_contains_all_required_fields() -> None:
    p = build_prompt(
        name="АО Юр-Эксперт",
        inn="7707083893",
        website="https://urexpert.example",
        niche="legal",
    )
    assert "АО Юр-Эксперт" in p
    assert "7707083893" in p
    assert "https://urexpert.example" in p
    assert "Юридические и консалтинговые компании" in p  # iz NICHE_DESCRIPTIONS["legal"]
    # JSON-skeleton dolzhen byt' (model' otvechaet strogo JSON-om)
    assert '"site_summary"' in p
    assert '"network_type"' in p
    assert '"is_matched"' in p
    assert '"confidence"' in p
    assert '"evidence"' in p
    # Yazyk otveta -- russkiy
    assert "русск" in p.lower()


def test_build_prompt_unknown_niche_raises() -> None:
    with pytest.raises(KeyError):
        build_prompt(
            name="X",
            inn="1234567890",
            website="https://x.example",
            niche="alien_niche_42",
        )


def test_build_prompt_demands_strict_json() -> None:
    """Promtp dolzhen yasno zapretit' markdown-obyortku vokrug JSON."""
    p = build_prompt(
        name="X",
        inn="1234567890",
        website="https://x.example",
        niche="legal",
    )
    # Klyuchevye ogranicheniya
    assert "markdown" in p.lower()
    assert "JSON" in p
```

- [ ] **Step 2: Запустить — должен упасть**

Run: `pytest tests/test_site_reality_prompt.py -v`
Expected: FAIL — `ModuleNotFoundError`.

- [ ] **Step 3: Реализовать**

Create `backend/agents/site_reality/prompts.py`:

```python
"""Sborka promtpa dlya Site Reality Check.

Versiya zafiksirovana v SITE_REALITY_PROMPT_VERSION i propisyvaetsya v
SiteRealityResult.prompt_version (i v enrichment.site_reality.prompt_version).
Pri lyubom izmenenii formulirovok -- bump versii.
"""
from __future__ import annotations

from backend.agents.site_reality.niche_descriptions import NICHE_DESCRIPTIONS

SITE_REALITY_PROMPT_VERSION = "v1.0"


def build_prompt(*, name: str, inn: str, website: str, niche: str) -> str:
    """Sobrat' user-promtp dlya Perplexity Sonar.

    Args:
        name: nazvanie kompanii (iz DaData).
        inn: ИНН (10/12 simvolov).
        website: polnyy URL sayta s skhemoy.
        niche: identifikator niche-preseta (klyuch v NICHE_DESCRIPTIONS).

    Raises:
        KeyError: esli niche otsutstvuet v NICHE_DESCRIPTIONS.
    """
    niche_description = NICHE_DESCRIPTIONS[niche]
    return (
        "Ты бизнес-аналитик. Изучи сайт компании и ответь СТРОГО в формате JSON.\n\n"
        f"Компания: {name}\n"
        f"ИНН: {inn}\n"
        f"Сайт: {website}\n\n"
        "Наша целевая ниша для этой кампании:\n"
        f"{niche_description}\n\n"
        f"Открой сайт {website}. Прочитай главную страницу и раздел "
        "«О компании»/«Услуги».\n"
        "Изучи сайт на любом языке (даже если он на английском), но все "
        "ответы в JSON пиши строго на русском языке.\n\n"
        "Ответь на 5 вопросов:\n\n"
        "1. site_summary: 2-3 предложения о том, чем компания РЕАЛЬНО "
        "занимается (по сайту, не по реестру). На русском.\n\n"
        "2. network_type: одно из:\n"
        '   - "hq"          — головной офис или самостоятельная компания\n'
        '   - "branch"      — региональный филиал сети с HQ в другом городе\n'
        '   - "independent" — невозможно определить, либо одиночный офис малого бизнеса\n'
        '   Если "branch" — отдельно укажи branch_of_name: имя сети.\n\n'
        "3. is_matched: true/false — соответствует ли реальная деятельность "
        "компании нашей целевой нише, описанной выше? Сравнивай ПО СМЫСЛУ, "
        "не по кодам. Пример: если ниша «юристы», а на сайте «юр.услуги "
        "для бизнеса» — true, даже если в реестре ОКВЭД 70.22 «консалтинг».\n\n"
        "4. confidence: 0.0..1.0 — насколько ты уверен в is_matched.\n"
        "   <0.7 если сайт пустой, ботозащищён, не открылся, или активность не ясна.\n\n"
        "5. evidence: 1-3 коротких цитаты с сайта (≤80 символов каждая), "
        "на которых основан вывод. Пустой список если сайт не открылся.\n\n"
        "Ответ — РОВНО ОДИН JSON-объект, без markdown-блоков и комментариев:\n"
        "{\n"
        '  "site_summary": "...",\n'
        '  "network_type": "hq|branch|independent",\n'
        '  "branch_of_name": null,\n'
        '  "is_matched": true,\n'
        '  "confidence": 0.85,\n'
        '  "evidence": ["...", "..."]\n'
        "}\n"
    )
```

- [ ] **Step 4: Запустить тесты**

Run: `pytest tests/test_site_reality_prompt.py -v`
Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/site_reality/prompts.py tests/test_site_reality_prompt.py
git commit -m "feat(sprint15): promtp Site Reality Check v1.0 + versionirovanie"
```

---

## Task 5: Парсер ответа Perplexity + runner

**Files:**
- Create: `backend/agents/site_reality/parser.py`
- Create: `backend/agents/site_reality/runner.py`
- Modify: `backend/agents/site_reality/__init__.py` (раскомментировать `check_site_reality` импорт)
- Create: `tests/test_site_reality_parser.py`
- Create: `tests/test_site_reality_runner.py`

### 5a. Парсер

- [ ] **Step 1: Написать падающий тест парсера**

Create `tests/test_site_reality_parser.py`:

```python
"""Sprint 15: parser otveta Perplexity + post-validatsiya."""
from __future__ import annotations

from backend.agents.site_reality.parser import parse_response


def _full_json(**overrides: object) -> str:
    base = {
        "site_summary": "Юридические услуги для бизнеса в Москве, более 15 лет.",
        "network_type": "hq",
        "branch_of_name": None,
        "is_matched": True,
        "confidence": 0.85,
        "evidence": ["Юр.сопровождение бизнеса"],
    }
    base.update(overrides)  # type: ignore[arg-type]
    import json as _json

    return _json.dumps(base, ensure_ascii=False)


def test_parser_clean_json() -> None:
    res = parse_response(_full_json())
    assert res.is_matched is True
    assert res.network_type == "hq"
    assert res.confidence == 0.85
    assert res.skip_reason is None
    assert res.site_summary.startswith("Юридические")


def test_parser_strips_preamble() -> None:
    raw = "Here is the analysis you requested:\n\n" + _full_json()
    res = parse_response(raw)
    assert res.is_matched is True
    assert res.skip_reason is None


def test_parser_invalid_json() -> None:
    res = parse_response("not a json at all {{{}")
    assert res.skip_reason == "invalid_json"
    assert res.is_matched is None
    assert res.confidence == 0.0


def test_parser_invalid_network_type() -> None:
    res = parse_response(_full_json(network_type="branch_office"))  # ne v enume
    assert res.skip_reason == "invalid_json"
    assert res.is_matched is None


def test_parser_confidence_out_of_range() -> None:
    res = parse_response(_full_json(confidence=1.5))
    assert res.skip_reason == "invalid_json"


def test_parser_empty_summary_forces_skip() -> None:
    """site_summary < 30 simvolov -> confidence=0.0, is_matched=None, skip_reason."""
    res = parse_response(_full_json(site_summary="Сайт в разработке"))  # 17 simv
    assert res.skip_reason == "empty_summary"
    assert res.is_matched is None
    assert res.confidence == 0.0


def test_parser_evidence_capped_returns_skip() -> None:
    """Bol'she 3 tsitat -> Pydantic max_length=3 srazu padaet -> invalid_json."""
    res = parse_response(_full_json(evidence=["a", "b", "c", "d"]))
    assert res.skip_reason == "invalid_json"
```

Заметка: эти тесты не передают `inn`/`prompt_version` в `parse_response`, потому что они там не нужны — парсер только превращает строку в `_RealityRaw` и далее в `SiteRealityResult` с дефолтами полей. Метаданные `inn`/`elapsed_ms`/`prompt_version` проставляет runner после парсера. Но в тестах мы проверяем `SiteRealityResult` — значит парсер должен сам сконструировать его с **тестовыми дефолтами**. Чтобы не усложнять API, передаём метаданные параметрами с дефолтами:

- [ ] **Step 2: Запустить — должен упасть**

Run: `pytest tests/test_site_reality_parser.py -v`
Expected: FAIL — модуля нет.

- [ ] **Step 3: Реализовать парсер**

Create `backend/agents/site_reality/parser.py`:

```python
"""Parsing syrogo otveta Perplexity v SiteRealityResult.

Tsep' obrabotki:
  1. Regex vyrezaet pervyy {...}-obyekt (zashchita ot preambul).
  2. json.loads -> pri oshibke skip_reason="invalid_json".
  3. _RealityRaw validiruet tipy, diapazony, enum.
  4. Post-validatsiya: site_summary < MIN_SUMMARY_LEN -> skip_reason="empty_summary".
"""
from __future__ import annotations

import json
import re

from loguru import logger
from pydantic import ValidationError

from backend.agents.site_reality import MIN_SUMMARY_LEN
from backend.agents.site_reality.models import SiteRealityResult, _RealityRaw

_JSON_OBJECT_RE = re.compile(r"\{.*\}", re.DOTALL)


def _failed(reason: str, *, inn: str = "", elapsed_ms: int = 0, prompt_version: str = "v1.0") -> SiteRealityResult:
    return SiteRealityResult(
        inn=inn,
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason=reason,
        elapsed_ms=elapsed_ms,
        prompt_version=prompt_version,
    )


def parse_response(
    raw: str,
    *,
    inn: str = "",
    elapsed_ms: int = 0,
    prompt_version: str = "v1.0",
) -> SiteRealityResult:
    """Razobrat' syroy tekst-otvet Perplexity v SiteRealityResult.

    Fail-soft: lyubaya tekhnicheskaya oshibka -> skip_reason != None,
    is_matched=None, confidence=0.0. runner.py prokidyvaet metadannye
    (inn, elapsed_ms, prompt_version) cherez kwargs.
    """
    match = _JSON_OBJECT_RE.search(raw or "")
    if not match:
        logger.warning("site_reality: ne nashli JSON v otvete LLM (len={})", len(raw or ""))
        return _failed("invalid_json", inn=inn, elapsed_ms=elapsed_ms, prompt_version=prompt_version)

    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError as e:
        logger.warning("site_reality: json.loads upal: {}", e)
        return _failed("invalid_json", inn=inn, elapsed_ms=elapsed_ms, prompt_version=prompt_version)

    try:
        validated = _RealityRaw.model_validate(data)
    except ValidationError as e:
        logger.warning("site_reality: Pydantic-validatsiya upala: {}", e)
        return _failed("invalid_json", inn=inn, elapsed_ms=elapsed_ms, prompt_version=prompt_version)

    if len(validated.site_summary) < MIN_SUMMARY_LEN:
        logger.info(
            "site_reality: pustoy summary ({} simv) -> skip_reason=empty_summary",
            len(validated.site_summary),
        )
        return SiteRealityResult(
            inn=inn,
            site_summary=validated.site_summary,
            network_type=validated.network_type,
            is_matched=None,
            confidence=0.0,
            branch_of_name=validated.branch_of_name,
            evidence=list(validated.evidence),
            skip_reason="empty_summary",
            elapsed_ms=elapsed_ms,
            prompt_version=prompt_version,
        )

    return SiteRealityResult(
        inn=inn,
        site_summary=validated.site_summary,
        network_type=validated.network_type,
        is_matched=validated.is_matched,
        confidence=validated.confidence,
        branch_of_name=validated.branch_of_name,
        evidence=list(validated.evidence),
        skip_reason=None,
        elapsed_ms=elapsed_ms,
        prompt_version=prompt_version,
    )
```

- [ ] **Step 4: Запустить тесты парсера**

Run: `pytest tests/test_site_reality_parser.py -v`
Expected: 7 passed.

- [ ] **Step 5: Commit парсер**

```bash
git add backend/agents/site_reality/parser.py tests/test_site_reality_parser.py
git commit -m "feat(sprint15): parser otveta Perplexity + post-validatsiya empty_summary"
```

### 5b. Runner

- [ ] **Step 6: Написать тест runner'а (с моком OpenRouter)**

Сначала посмотри, как существующий тест мокает `_call_openrouter`:

```bash
grep -nE "_call_openrouter|monkeypatch.*openrouter" tests/test_llm_contact_verify.py | head -10
```

Create `tests/test_site_reality_runner.py`:

```python
"""Sprint 15: runner Site Reality Check -- vyzov Perplexity + fail-soft."""
from __future__ import annotations

import pytest

from backend.agents.site_reality.runner import check_site_reality


@pytest.fixture
def mock_llm_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Schastlivyy put': Perplexity vernul validnyy JSON."""

    async def fake_call(**kwargs: object) -> str:
        return (
            '{"site_summary": "Юридические услуги для бизнеса в Москве, более 15 лет.",'
            ' "network_type": "hq", "branch_of_name": null, "is_matched": true,'
            ' "confidence": 0.9, "evidence": ["Юр. услуги для бизнеса"]}'
        )

    monkeypatch.setattr(
        "backend.agents.site_reality.runner._call_openrouter", fake_call
    )


@pytest.fixture
def mock_llm_503(monkeypatch: pytest.MonkeyPatch) -> None:
    """Perplexity vernul oshibku -> SiteRealityResult so skip_reason."""

    async def fake_call(**kwargs: object) -> str:
        raise RuntimeError("503 Service Unavailable")

    monkeypatch.setattr(
        "backend.agents.site_reality.runner._call_openrouter", fake_call
    )


@pytest.mark.asyncio
async def test_check_site_reality_happy_path(mock_llm_ok: None) -> None:
    res = await check_site_reality(
        inn="7707083893",
        name="АО Юр-Эксперт",
        website="https://urexpert.example",
        niche="legal",
    )
    assert res.skip_reason is None
    assert res.is_matched is True
    assert res.network_type == "hq"
    assert res.confidence == 0.9
    assert res.inn == "7707083893"
    assert res.prompt_version.startswith("v")
    assert res.elapsed_ms >= 0


@pytest.mark.asyncio
async def test_check_site_reality_perplexity_error(mock_llm_503: None) -> None:
    res = await check_site_reality(
        inn="7707083893",
        name="X",
        website="https://x.example",
        niche="legal",
    )
    assert res.skip_reason == "perplexity_error"
    assert res.is_matched is None
    assert res.confidence == 0.0


@pytest.mark.asyncio
async def test_check_site_reality_unknown_niche(mock_llm_ok: None) -> None:
    """Esli vyzyvayushchy kod podsunul levyy niche -- fail-soft, ne padenie."""
    res = await check_site_reality(
        inn="1234567890",
        name="X",
        website="https://x.example",
        niche="alien_niche_42",
    )
    assert res.skip_reason == "perplexity_error"  # libo unknown_niche -- na vybor
    assert res.is_matched is None
```

- [ ] **Step 7: Запустить — упадёт на импорте runner'а**

Run: `pytest tests/test_site_reality_runner.py -v`
Expected: FAIL — `runner` модуль не существует.

- [ ] **Step 8: Реализовать runner**

Create `backend/agents/site_reality/runner.py`:

```python
"""Site Reality Check runner: odin vyzov Perplexity na lid.

Bez retry. Pri lyubom sboye -- fail-soft (skip_reason != None,
is_matched=None, confidence=0.0). final_stage_decision otpravit takie
lidy v DISCOVERED (pravilo #4).
"""
from __future__ import annotations

import time

from loguru import logger

from backend.agents.site_reality.parser import parse_response
from backend.agents.site_reality.prompts import (
    SITE_REALITY_PROMPT_VERSION,
    build_prompt,
)
from backend.agents.site_reality.models import SiteRealityResult
from backend.core.llm_router import _call_openrouter

MODEL_ID = "perplexity/sonar"
TEMPERATURE = 0.1
MAX_TOKENS = 800

_SYSTEM_PROMPT = (
    "Ты бизнес-аналитик, который анализирует сайты компаний для определения "
    "их реальной деятельности и принадлежности к сетям. Отвечай строго "
    "в формате JSON, без markdown-обёртки."
)


async def check_site_reality(
    *,
    inn: str,
    name: str,
    website: str,
    niche: str,
) -> SiteRealityResult:
    """Odin vyzov Perplexity dlya lida.

    Args:
        inn: ИНН (dlya logov i tela otveta).
        name: nazvanie kompanii.
        website: polnyy URL sayta.
        niche: identifikator niche-preseta kampanii (klyuch v NICHE_DESCRIPTIONS).

    Returns:
        SiteRealityResult so skip_reason=None pri uspekhe, ili so skip_reason
        ("perplexity_error" | "invalid_json" | "empty_summary") pri sboye.
    """
    started = time.monotonic()
    try:
        user_prompt = build_prompt(name=name, inn=inn, website=website, niche=niche)
    except KeyError:
        logger.warning("site_reality: neizvestnyy niche '{}', fail-soft", niche)
        return _failed_result(inn, "perplexity_error", started)

    try:
        raw = await _call_openrouter(
            model=MODEL_ID,
            system_prompt=_SYSTEM_PROMPT,
            user_prompt=user_prompt,
            temperature=TEMPERATURE,
            max_tokens=MAX_TOKENS,
        )
    except Exception as e:  # noqa: BLE001 -- fail-soft po dizaynu
        logger.warning("site_reality: Perplexity upal dlya ИНН {}: {}", inn, e)
        return _failed_result(inn, "perplexity_error", started)

    elapsed_ms = int((time.monotonic() - started) * 1000)
    return parse_response(
        raw,
        inn=inn,
        elapsed_ms=elapsed_ms,
        prompt_version=SITE_REALITY_PROMPT_VERSION,
    )


def _failed_result(inn: str, reason: str, started: float) -> SiteRealityResult:
    return SiteRealityResult(
        inn=inn,
        site_summary=None,
        network_type=None,
        is_matched=None,
        confidence=0.0,
        branch_of_name=None,
        evidence=[],
        skip_reason=reason,
        elapsed_ms=int((time.monotonic() - started) * 1000),
        prompt_version=SITE_REALITY_PROMPT_VERSION,
    )
```

**Важно:** проверь, что сигнатура `_call_openrouter` совпадает с тем что в [backend/core/llm_router.py:105](../../../backend/core/llm_router.py#L105). Если параметры называются иначе (например `messages` вместо `system_prompt`/`user_prompt`) — адаптируй вызов. Не угадывай, прочитай файл.

- [ ] **Step 9: Раскомментировать импорт в `__init__.py`**

Modify `backend/agents/site_reality/__init__.py`:

```python
from backend.agents.site_reality.models import SiteRealityResult
from backend.agents.site_reality.runner import check_site_reality
```

(Просто убери `# ` перед строкой импорта runner'а, если она была закомментирована в Task 2.)

- [ ] **Step 10: Запустить тесты runner'а**

Run: `pytest tests/test_site_reality_runner.py -v`
Expected: 3 passed.

- [ ] **Step 11: Прогнать весь site_reality модуль**

Run: `pytest tests/test_site_reality_models.py tests/test_site_reality_niche_descriptions.py tests/test_site_reality_prompt.py tests/test_site_reality_parser.py tests/test_site_reality_runner.py -v`
Expected: всё зелёное (~20 тестов).

- [ ] **Step 12: Commit**

```bash
git add backend/agents/site_reality/runner.py backend/agents/site_reality/__init__.py tests/test_site_reality_runner.py
git commit -m "feat(sprint15): runner check_site_reality + fail-soft na Perplexity-oshibke"
```

---

## Task 6: `final_stage_decision` — чистая функция выбора стадии

**Files:**
- Modify: `backend/agents/hunter/runner.py` (добавить функцию, не врезать в `_process_one` пока)
- Create: `tests/test_final_stage_decision.py`

- [ ] **Step 1: Написать падающий тест**

Create `tests/test_final_stage_decision.py`:

```python
"""Sprint 15: final_stage_decision -- chistaya funktsiya vybora stadii lida.

Tabletsa pravil (sm. spec Sprint 15 §2.4):
  1. chosen_email is None -> DROP
  2. is_low_quality -> LOW_CONTACT_QUALITY
  3. reality_result is None -> DISCOVERED
  4. reality_result.skip_reason != None -> DISCOVERED
  5. is_matched=False & confidence >= 0.7 -> REALITY_CHECK_FAILED
  6. is_matched=False & confidence < 0.7 -> DISCOVERED
  7. is_matched=True -> DISCOVERED
"""
from __future__ import annotations

import pytest

from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass
from backend.agents.hunter.runner import final_stage_decision
from backend.agents.site_reality.models import SiteRealityResult
from backend.db.models import LeadStage


def _contact(
    *,
    chosen_email: str | None = "a@example.ru",
    is_low_quality: bool = False,
    website: str | None = "https://example.ru",
) -> ContactSearchResult:
    return ContactSearchResult(
        inn="7707083893",
        chosen_email=chosen_email,
        chosen_class=EmailClass.PERSONAL if chosen_email else None,
        chosen_score=80,
        is_low_quality=is_low_quality,
        is_public_provider=False,
        email_source="dadata" if chosen_email else None,
        website=website,
    )


def _reality(
    *,
    is_matched: bool | None,
    confidence: float,
    network_type: str | None = "hq",
    skip_reason: str | None = None,
) -> SiteRealityResult:
    return SiteRealityResult(
        inn="7707083893",
        site_summary="X" * 60 if not skip_reason else None,
        network_type=network_type,
        is_matched=is_matched,
        confidence=confidence,
        branch_of_name=None,
        evidence=[],
        skip_reason=skip_reason,
        elapsed_ms=100,
        prompt_version="v1.0",
    )


def test_rule_1_no_email_drops() -> None:
    stage = final_stage_decision(_contact(chosen_email=None), None)
    assert stage == LeadStage.DROPPED


def test_rule_2_low_quality_quarantines() -> None:
    stage = final_stage_decision(_contact(is_low_quality=True), None)
    assert stage == LeadStage.LOW_CONTACT_QUALITY


def test_rule_3_reality_none_discovers() -> None:
    """Skip-uslovie ili kill-switch -> DISCOVERED."""
    stage = final_stage_decision(_contact(), None)
    assert stage == LeadStage.DISCOVERED


def test_rule_4_reality_skipped_discovers() -> None:
    """Fail-soft: Perplexity upal -> DISCOVERED, ne blokiruem voronku."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=None, confidence=0.0, skip_reason="perplexity_error"),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_5_mismatch_high_confidence_fails() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.85),
    )
    assert stage == LeadStage.REALITY_CHECK_FAILED


def test_rule_5_threshold_exact_07_fails() -> None:
    """Granitsa porogа >= 0.7 vklyuchitel'no."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.7),
    )
    assert stage == LeadStage.REALITY_CHECK_FAILED


def test_rule_6_mismatch_low_confidence_discovers() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=False, confidence=0.5),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_7_matched_discovers() -> None:
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=True, confidence=0.9),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_7_matched_branch_discovers() -> None:
    """Filial'y NE idut v karantin: tselevaya kompaniya, drugoy pitch."""
    stage = final_stage_decision(
        _contact(),
        _reality(is_matched=True, confidence=0.85, network_type="branch"),
    )
    assert stage == LeadStage.DISCOVERED


def test_rule_priority_no_email_beats_everything() -> None:
    """Pravilo 1 srabatyvaet, dazhe esli reality vyglyadit otlichno."""
    stage = final_stage_decision(
        _contact(chosen_email=None),
        _reality(is_matched=True, confidence=0.95),
    )
    assert stage == LeadStage.DROPPED
```

- [ ] **Step 2: Запустить — упадёт на импорте `final_stage_decision`**

Run: `pytest tests/test_final_stage_decision.py -v`
Expected: FAIL — `ImportError: cannot import name 'final_stage_decision'`.

- [ ] **Step 3: Реализовать функцию**

Modify `backend/agents/hunter/runner.py` — добавить чистую функцию в начало файла, сразу после импортов. Не врезаем в `_process_one` пока (это Task 8).

Сначала добавь импорты в шапку файла (если их там нет):

```python
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.site_reality import CONFIDENCE_THRESHOLD
from backend.agents.site_reality.models import SiteRealityResult
```

Добавь функцию (помести её перед `class HunterStats`):

```python
def final_stage_decision(
    contact_result: ContactSearchResult,
    reality_result: SiteRealityResult | None,
) -> "LeadStage":
    """Sprint 15: vybor finalnoy stadii lida posle contact_finder + Site Reality.

    Pravila v poryadke proverki (sm. spec §2.4):
      1. Net email -> DROPPED
      2. info@-uroven' -> LOW_CONTACT_QUALITY
      3. Reality propushcheno (kill-switch / no_website / low_contact_quality) -> DISCOVERED
      4. Reality fail-soft (skip_reason != None) -> DISCOVERED
      5. Mismatch + confidence >= porog -> REALITY_CHECK_FAILED
      6. Mismatch + confidence < porog -> DISCOVERED (ruchnaya proverka)
      7. Match (vklyuchaya filial'y) -> DISCOVERED

    Chistaya funktsiya: bez sobytiy, bez BD, bez seti. Polnost'yu testiruema.
    """
    from backend.db.models import LeadStage  # lokal'nyy import -- izbegaem tsiklov

    if contact_result.chosen_email is None:
        return LeadStage.DROPPED
    if contact_result.is_low_quality:
        return LeadStage.LOW_CONTACT_QUALITY
    if reality_result is None:
        return LeadStage.DISCOVERED
    if reality_result.skip_reason is not None:
        return LeadStage.DISCOVERED
    if reality_result.is_matched is False and reality_result.confidence >= CONFIDENCE_THRESHOLD:
        return LeadStage.REALITY_CHECK_FAILED
    return LeadStage.DISCOVERED
```

- [ ] **Step 4: Запустить тесты — должны пройти**

Run: `pytest tests/test_final_stage_decision.py -v`
Expected: 10 passed.

- [ ] **Step 5: Прогнать связанные тесты на регрессию**

Run: `pytest tests/test_hunter_api.py tests/test_hunter_contact_enrichment.py tests/test_hunter_upsert_safety.py -v`
Expected: всё зелёное, ничего не сломано добавлением функции.

- [ ] **Step 6: Commit**

```bash
git add backend/agents/hunter/runner.py tests/test_final_stage_decision.py
git commit -m "feat(sprint15): final_stage_decision -- chistaya funktsiya vybora stadii"
```

---

## Task 7: Регрессионный golden test (ОКВЭД 70.22 → niche=legal → DISCOVERED)

**Files:**
- Create: `tests/test_site_reality_regression.py`

- [ ] **Step 1: Написать тест**

Create `tests/test_site_reality_regression.py`:

```python
"""
REGRESSION: ТЕСТ НА СЕМАНТИЧЕСКОЕ СООТВЕТСТВИЕ ОКВЭД 70.22 → НИША LEGAL.

Защищает от случайной поломки логики «семантика > коды» при изменении
промпта Reality Check, парсера, или final_stage_decision. См. Sprint 15
spec §1 «Критерии успеха» и §9.3.

Сценарий: лид с ОКВЭД 70.22 («консультирование по вопросам коммерческой
деятельности и управления») — но на сайте написано «юридические услуги
для бизнеса». При niche=legal в Hunter-кампании этот лид ДОЛЖЕН пройти
как DISCOVERED, а не попасть в REALITY_CHECK_FAILED. Семантика > коды.

ЭТОТ ТЕСТ НЕ УДАЛЯЕТСЯ при будущих рефакторингах Sprint 15+.
"""
from __future__ import annotations

import pytest

from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass
from backend.agents.hunter.runner import final_stage_decision
from backend.agents.site_reality.parser import parse_response
from backend.db.models import LeadStage


# Тестовый «ответ Perplexity» для компании с ОКВЭД 70.22, чей сайт
# про юр.услуги. is_matched=True (соответствует нише legal), confidence
# высокий — модель уверена в семантическом соответствии.
PERPLEXITY_RESPONSE_70_22_LEGAL = (
    '{"site_summary": "Юридическое сопровождение бизнеса: договоры, споры с ФНС,'
    ' представительство в судах. Более 10 лет на рынке.",'
    ' "network_type": "hq", "branch_of_name": null,'
    ' "is_matched": true, "confidence": 0.85,'
    ' "evidence": ["Юридическое сопровождение бизнеса"]}'
)


def test_regression_70_22_with_legal_site_goes_to_discovered() -> None:
    # 1. Parser pravil'no chitaet otvet Perplexity.
    reality = parse_response(
        PERPLEXITY_RESPONSE_70_22_LEGAL,
        inn="7707083893",
        elapsed_ms=500,
        prompt_version="v1.0",
    )
    assert reality.skip_reason is None
    assert reality.is_matched is True
    assert reality.confidence == 0.85

    # 2. final_stage_decision otpravlyaet lid v DISCOVERED, NE v REALITY_CHECK_FAILED.
    contact = ContactSearchResult(
        inn="7707083893",
        chosen_email="director@urexpert.example",
        chosen_class=EmailClass.PERSONAL,
        chosen_score=80,
        is_low_quality=False,
        is_public_provider=False,
        email_source="dadata",
        website="https://urexpert.example",
    )
    stage = final_stage_decision(contact, reality)
    assert stage == LeadStage.DISCOVERED, (
        "REGRESSION: lid s OKVED 70.22 i sajtom pro yur.uslugi pri niche=legal "
        "DOLZHEN byt' DISCOVERED. Esli etot test upal -- semantika i kody "
        "perepustalis' v promtpe ili decision-loop. Sm. spec Sprint 15 §1."
    )
```

- [ ] **Step 2: Запустить тест — должен пройти**

Run: `pytest tests/test_site_reality_regression.py -v`
Expected: 1 passed.

- [ ] **Step 3: Commit**

```bash
git add tests/test_site_reality_regression.py
git commit -m "test(sprint15): regression golden -- OKVED 70.22 -> niche=legal -> DISCOVERED"
```

---

## Task 8: Настройки + врезка Reality Check в Hunter runner

**Files:**
- Modify: `backend/core/settings.py` (новые поля)
- Modify: `backend/agents/hunter/runner.py` (`HunterStats` + врезка в `_process_one`)
- Create: `tests/test_hunter_reality_integration.py`

### 8a. Настройки

- [ ] **Step 1: Прочитать settings.py**

Открой [backend/core/settings.py](../../../backend/core/settings.py) и посмотри паттерн объявления полей (pydantic-settings).

- [ ] **Step 2: Добавить три поля**

Modify `backend/core/settings.py` — в класс Settings добавь:

```python
site_reality_enabled: bool = True
site_reality_confidence_threshold: float = 0.7
site_reality_min_summary_len: int = 30
```

Сохрани в стиле, который уже используется в файле (Field с описанием, или просто typed default — как там сейчас).

- [ ] **Step 3: Локальный sanity-check**

Run:

```bash
python -c "from backend.core.settings import settings; print(settings.site_reality_enabled, settings.site_reality_confidence_threshold, settings.site_reality_min_summary_len)"
```

Expected: `True 0.7 30`.

### 8b. Hunter runner — врезка + статистика

- [ ] **Step 4: Прочитать `_process_one`**

Открой [backend/agents/hunter/runner.py](../../../backend/agents/hunter/runner.py), найди функцию `_process_one` (около строки 536) — в неё врезаем вызов Reality Check.

Также найди `class HunterStats` (около строки 64) — в него добавляем новые счётчики.

- [ ] **Step 5: Написать интеграционный тест**

Create `tests/test_hunter_reality_integration.py`:

```python
"""Sprint 15: integratsiya Reality Check v Hunter _process_one.

Mokaem contact_finder i site_reality.runner, smotrim:
  - chto pri site_reality_enabled=False vyzov propuskaetsya;
  - chto pri no_website vyzov propuskaetsya;
  - chto pri uspekhe SiteRealityResult.to_enrichment_dict() popadaet v lead.enrichment;
  - chto HunterStats schitaet called/succeeded/skipped/failed razdel'no.
"""
from __future__ import annotations

# TODO: napisat' integratsionnyy test po obraztsu tests/test_hunter_contact_enrichment.py.
# Smotret' kak tam mokayutsya istochniki cherez monkeypatch.setattr.
# Klyuchevye proverki (poimennye):
#
# 1. test_reality_skipped_when_disabled:
#    - settings.site_reality_enabled = False
#    - vyzvat' _process_one s lidom, u kotorogo est' email i website
#    - assert: stats.site_reality_skipped == 1, site_reality_called == 0
#    - assert: lead.enrichment.get("site_reality") nikogda ne sozdaetsya
#
# 2. test_reality_skipped_when_no_website:
#    - contact_finder vernul ContactSearchResult(website=None, chosen_email="x@y.ru")
#    - assert: site_reality_skipped == 1, site_reality_called == 0
#    - assert: stage = DISCOVERED
#
# 3. test_reality_called_on_happy_path:
#    - contact_finder vernul valid email + website
#    - mock check_site_reality vernul is_matched=True, confidence=0.9
#    - assert: site_reality_called == 1, site_reality_succeeded == 1
#    - assert: lead.enrichment["site_reality"]["is_matched"] is True
#    - assert: stage = DISCOVERED
#
# 4. test_reality_check_failed_quarantines:
#    - mock check_site_reality vernul is_matched=False, confidence=0.85
#    - assert: stage = REALITY_CHECK_FAILED
#    - assert: reality_check_failed_count == 1
#
# 5. test_reality_branch_detection_counted:
#    - mock vernul is_matched=True, network_type="branch", branch_of_name="ФИЕРА"
#    - assert: stage = DISCOVERED (NE karantin)
#    - assert: branch_detected_count == 1
#    - assert: enrichment["site_reality"]["network_type"] == "branch"
#
# 6. test_reality_perplexity_error_falls_through:
#    - mock check_site_reality vernul skip_reason="perplexity_error"
#    - assert: site_reality_failed == 1 (NE skipped!)
#    - assert: stage = DISCOVERED (fail-soft)

import pytest

pytest.skip(
    "Implementatsiya integratsionnogo testa Task 8b -- pishi po commentariyam vyshe."
    " Stsenarii konkretnye, ne svobodnaya forma.",
    allow_module_level=True,
)
```

(Этот тест — заглушка с подробными комментариями. Конкретные тесты с моками `monkeypatch` пиши, опираясь на образец `tests/test_hunter_contact_enrichment.py`, заменив `pytest.skip(...)` на реальные функции.)

- [ ] **Step 6: Расширить HunterStats**

Modify `backend/agents/hunter/runner.py` в `class HunterStats` (около строки 64):

```python
# Sprint 15: telemetry Reality Check
site_reality_called: int = 0
site_reality_succeeded: int = 0
site_reality_skipped: int = 0  # net website / low_contact_quality / kill-switch
site_reality_failed: int = 0   # perplexity_error / invalid_json / empty_summary
reality_check_failed_count: int = 0
branch_detected_count: int = 0
low_confidence_count: int = 0
```

- [ ] **Step 7: Врезать вызов в `_process_one`**

Modify `backend/agents/hunter/runner.py:_process_one` — после получения `contact_result`, до `_upsert_lead`. Псевдо-патч (точное место — после строки, где `contact_result` уже посчитан и принято решение что лид сохраняется):

```python
# Sprint 15: Site Reality Check (vyzyvaem tol'ko esli est' smysl)
reality_result: SiteRealityResult | None = None
should_call_reality = (
    settings.site_reality_enabled
    and contact_result.chosen_email is not None
    and not contact_result.is_low_quality
    and contact_result.website is not None
)
if should_call_reality:
    stats.site_reality_called += 1
    reality_result = await check_site_reality(
        inn=lead["inn"],
        name=lead["name"],
        website=contact_result.website,
        niche=job.niche_preset,  # ili kak preset peredayotsya v _process_one
    )
    if reality_result.skip_reason is None:
        stats.site_reality_succeeded += 1
    elif reality_result.skip_reason == "perplexity_error":
        stats.site_reality_failed += 1
    elif reality_result.skip_reason == "invalid_json":
        stats.site_reality_failed += 1
    elif reality_result.skip_reason == "empty_summary":
        stats.site_reality_failed += 1
    if reality_result.network_type == "branch":
        stats.branch_detected_count += 1
    if reality_result.is_matched is False and reality_result.confidence < CONFIDENCE_THRESHOLD:
        stats.low_confidence_count += 1
else:
    # propusk: net sayta, info@-karantin, ili kill-switch
    if contact_result.chosen_email is not None and not contact_result.is_low_quality:
        # eto deystvitel'no "propusk", a ne DROP/karantin -- schitaem v skipped
        stats.site_reality_skipped += 1

# Finalnaya stadiya
stage = final_stage_decision(contact_result, reality_result)
if stage == LeadStage.REALITY_CHECK_FAILED:
    stats.reality_check_failed_count += 1

# V _upsert_lead peredayot reality_result.to_enrichment_dict() v enrichment["site_reality"]
```

**Подразумевается:**
- `lead["inn"]`, `lead["name"]` — это уже доступные в `_process_one` поля (проверь по существующему коду).
- `job.niche_preset` — если в `_process_one` job не передаётся, пробрось его через сигнатуру (это уже сделано в Sprint 13).
- Запись в `enrichment["site_reality"]` делается в существующей логике `_upsert_lead` — нужно добавить условный merge только если `reality_result is not None`.

- [ ] **Step 8: Реализовать оставшиеся интеграционные тесты**

Замени `pytest.skip` в `tests/test_hunter_reality_integration.py` на реальные тесты по комментариям. Используй `monkeypatch.setattr("backend.agents.hunter.runner.check_site_reality", fake_check)` для подмены вызова.

- [ ] **Step 9: Запустить тесты**

Run: `pytest tests/test_hunter_reality_integration.py tests/test_final_stage_decision.py tests/test_hunter_contact_enrichment.py -v`
Expected: всё зелёное.

- [ ] **Step 10: Commit**

```bash
git add backend/core/settings.py backend/agents/hunter/runner.py tests/test_hunter_reality_integration.py
git commit -m "feat(sprint15): vrezka Site Reality v Hunter _process_one + HunterStats"
```

---

## Task 9: Pain-Mapper v9.8 — site_summary + branch-ветка в user-промпте

**Files:**
- Modify: `backend/agents/pain_mapper/prompts.py` (bump версии, новый блок в `build_user_prompt`, branch-ветка)
- Modify: `backend/agents/pain_mapper/runner.py` (чтение `site_reality` из enrichment, проброс)
- Create: `tests/test_pain_mapper_v98_branch.py`

- [ ] **Step 1: Написать падающий тест**

Create `tests/test_pain_mapper_v98_branch.py`:

```python
"""Sprint 15: Pain-Mapper v9.8 -- site_summary v promtpe + branch-vetka.

Vetka 1 (obychnyy lid, site_summary est'): promtp soderzhit blok
"РЕАЛЬНЫЙ БИЗНЕС С САЙТА" i niche-blok ostaetsya.
Vetka 2 (filial seti): vmesto niche-bloka -- branch-blok s prosbo'y
pereslat' v HQ. niche-blok DOLZHEN otsutstvovat'.
Vetka 3 (fail-soft, site_summary pust): blok "РЕАЛЬНЫЙ БИЗНЕС С САЙТА"
otsutstvuet, promtp identichen v9.7 v chasti niche-bloka.
"""
from __future__ import annotations

import pytest

from backend.agents.pain_mapper.prompts import (
    PAIN_MAPPER_VERSION,
    build_user_prompt,
)


def test_pain_mapper_version_bumped_to_v98() -> None:
    assert PAIN_MAPPER_VERSION == "v9.8"


def _enrichment_with_reality(**overrides: object) -> dict:
    base = {
        "http_probe": {"site_alive": True},
        "site_reality": {
            "site_summary": "Юридическое сопровождение бизнеса, более 10 лет на рынке.",
            "network_type": "hq",
            "is_matched": True,
            "confidence": 0.85,
            "branch_of_name": None,
            "evidence": ["Юр. сопровождение бизнеса"],
            "skip_reason": None,
            "prompt_version": "v1.0",
        },
    }
    base["site_reality"].update(overrides)  # type: ignore[union-attr]
    return base


def test_v98_normal_lead_with_site_summary_inserts_block() -> None:
    p = build_user_prompt(
        name="АО Юр-Эксперт",
        okved_main="69.10",
        revenue_rub=50_000_000,
        employees=20,
        features={"has_website": True},
        enrichment=_enrichment_with_reality(),
        relax_threshold=False,
        fio_director="Иванов Иван Иванович",
    )
    assert "РЕАЛЬНЫЙ БИЗНЕС С САЙТА" in p
    assert "Юридическое сопровождение бизнеса" in p
    # niche-blok ostaetsya (eto NE filial)
    assert "package = «Авто-Юрист»" in p


def test_v98_branch_office_replaces_niche_block() -> None:
    enrichment = _enrichment_with_reality(
        network_type="branch",
        branch_of_name="ФИЕРА",
    )
    p = build_user_prompt(
        name='АО "ФИЕРА-ЕКБ"',
        okved_main="46.74",
        revenue_rub=200_000_000,
        employees=15,
        features={"has_website": True},
        enrichment=enrichment,
        relax_threshold=False,
        fio_director="Петров Петр Петрович",
    )
    assert "ФИЛИАЛ СЕТИ" in p  # branch-blok prisutstvuet
    assert "ФИЕРА" in p
    assert "мостик к ЛПР" in p or "перешлите" in p or "переслать" in p
    # niche-blok DOLZHEN otsutstvovat' v polnoy forme
    assert "package = «Авто-Сейлз»" not in p  # standartnyy niche-blok ne vstavlen
    # No JSON-pole package vse ravno dolzhno byt' upomyanuto kak instrutsiya
    assert "package" in p


def test_v98_fail_soft_when_no_site_reality_block() -> None:
    """Esli site_reality otsutstvuet (Reality Check skipnulsya) -- prompt = v9.7."""
    p = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={"has_website": True},
        enrichment={"http_probe": {"site_alive": True}},  # bez site_reality
        relax_threshold=False,
        fio_director=None,
    )
    assert "РЕАЛЬНЫЙ БИЗНЕС С САЙТА" not in p
    assert "ФИЛИАЛ СЕТИ" not in p
    assert "package = «Авто-Юрист»" in p  # standartnyy niche-blok rabotaet


def test_v98_evidence_block_inserted_only_when_non_empty() -> None:
    # S evidence:
    p1 = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={},
        enrichment=_enrichment_with_reality(),
        relax_threshold=False,
        fio_director=None,
    )
    assert "Цитаты с сайта" in p1

    # Bez evidence (pustoy spisok):
    p2 = build_user_prompt(
        name="X",
        okved_main="69.10",
        revenue_rub=10_000_000,
        employees=5,
        features={},
        enrichment=_enrichment_with_reality(evidence=[]),
        relax_threshold=False,
        fio_director=None,
    )
    assert "Цитаты с сайта" not in p2
```

- [ ] **Step 2: Запустить — должен упасть на ассертах**

Run: `pytest tests/test_pain_mapper_v98_branch.py -v`
Expected: FAIL — `assert PAIN_MAPPER_VERSION == "v9.8"` (текущее значение v9.7), и остальные тесты.

- [ ] **Step 3: Bump версии**

Modify `backend/agents/pain_mapper/prompts.py` — найди `PAIN_MAPPER_VERSION` (или эквивалент) и обнови до `"v9.8"`. Если константа в [backend/agents/pain_mapper/runner.py](../../../backend/agents/pain_mapper/runner.py) или в `settings.py` — обнови там, и в тесте поправь импорт.

- [ ] **Step 4: Добавить чтение site_reality в `build_user_prompt`**

Modify `backend/agents/pain_mapper/prompts.py:build_user_prompt` — добавь в начале функции:

```python
site_reality = (enrichment or {}).get("site_reality") or {}
site_summary = site_reality.get("site_summary")
evidence = site_reality.get("evidence") or []
network_type = site_reality.get("network_type")
branch_of_name = site_reality.get("branch_of_name") or ""
is_branch_office = (network_type == "branch")
```

- [ ] **Step 5: Собрать site_reality_block**

В том же `build_user_prompt`, перед сборкой финального промпта:

```python
site_reality_block = ""
if site_summary:
    site_reality_block = (
        "\n\nРЕАЛЬНЫЙ БИЗНЕС С САЙТА (используй для адаптации боли под конкретный продукт):\n"
        f"{site_summary}\n"
    )
    if evidence:
        evidence_lines = "\n".join(f'- "{e}"' for e in evidence[:3])
        site_reality_block += (
            "\nЦитаты с сайта (можешь использовать максимум одну, ТОЛЬКО если она "
            "на 100% органично ложится в письмо; если сомневаешься — пиши без цитаты):\n"
            f"{evidence_lines}\n"
        )
```

- [ ] **Step 6: Собрать branch_block, заменяющий niche_block**

В той же функции:

```python
if is_branch_office:
    branch_label = f"сети «{branch_of_name}»" if branch_of_name else "крупной сети"
    niche_block = (
        f"ЭТО ФИЛИАЛ СЕТИ — НЕ ПИШИ ОБЫЧНЫЙ PITCH.\n"
        f"Компания «{name}» — региональный филиал {branch_label}. Решения\n"
        f"по ИИ-автоматизации скорее всего принимаются в головном офисе.\n\n"
        f"Письмо должно:\n"
        f"- начинаться с признания факта филиала («Знаю, что вы — филиал сети ...»);\n"
        f"- содержать вежливую просьбу переслать письмо коллегам из HQ\n"
        f"  (ИТ-директору или ЛПР по автоматизации);\n"
        f"- НЕ быть полноценным pitch'ем — это мостик к ЛПР, а не продажа.\n\n"
        f"Не используй стандартный шаблон письма для ниши «{niche}» — он здесь\n"
        f"вторичен. JSON-поле `package` всё равно верни как «{niche}» (это для\n"
        f"внутренней логики).\n"
    )
# else: niche_block sobiraetsya kak ran'she (v9.7 logika)
```

(Точное место — там где сейчас собирается `niche_block`. Не дублируй существующую логику, оберни её в `else`.)

- [ ] **Step 7: Вставить site_reality_block в финальную строку промпта**

В `return (f"{niche_block}\n\n" "КОМПАНИЯ:\n" ...)` добавь `site_reality_block` сразу после блока КОМПАНИЯ и до блока DIGITAL-СЛЕДЫ:

```python
return (
    f"{niche_block}\n\n"
    "КОМПАНИЯ:\n"
    ...  # как сейчас
    f"{director_line}"
    f"{site_reality_block}\n\n"
    "DIGITAL-СЛЕДЫ (Researcher):\n"
    ...
)
```

- [ ] **Step 8: Запустить тесты**

Run: `pytest tests/test_pain_mapper_v98_branch.py -v`
Expected: 4 passed.

- [ ] **Step 9: Прогон существующих тестов Pain-Mapper на регрессию**

Run: `pytest tests/test_pain_mapper.py tests/test_niche_router.py -v` (если такие есть; иначе — `pytest -k pain_mapper`)
Expected: всё зелёное.

- [ ] **Step 10: Commit**

```bash
git add backend/agents/pain_mapper/prompts.py backend/agents/pain_mapper/runner.py tests/test_pain_mapper_v98_branch.py
git commit -m "feat(sprint15): Pain-Mapper v9.8 -- site_summary v promtpe + branch-vetka"
```

---

## Task 10: Streamlit Inbox — блок Site Reality + вкладка `reality_check_failed`

**Files:**
- Modify: `frontend/streamlit_app.py` (или текущий файл с Inbox; уточни через `grep "low_contact_quality" frontend/`)

- [ ] **Step 1: Найти место рендера карточки лида**

Run: `grep -rn "low_contact_quality\|LOW_CONTACT_QUALITY" frontend/`

Найди код вкладки `low_contact_quality` из Sprint 14 — это образец.

- [ ] **Step 2: Добавить рендер блока Site Reality**

В функции рендера карточки лида (там где сейчас рендерится email, телефон, ОКВЭД) добавь:

```python
site_reality = (lead.enrichment or {}).get("site_reality")
if site_reality and site_reality.get("site_summary"):
    with st.expander("🌐 Site Reality Check", expanded=False):
        st.markdown(f"**Деятельность по сайту:**\n\n{site_reality['site_summary']}")

        nt = site_reality.get("network_type")
        if nt == "branch":
            branch = site_reality.get("branch_of_name") or "крупной сети"
            st.markdown(f"🌿 **Филиал** сети «{branch}»")
        elif nt == "hq":
            st.markdown("🏢 **Головной офис / самостоятельная компания**")
        elif nt == "independent":
            st.markdown("🏪 **Независимая компания**")

        is_matched = site_reality.get("is_matched")
        conf = site_reality.get("confidence", 0.0)
        if is_matched is True:
            st.markdown(f"✅ **Соответствие нише:** matched ({conf:.2f})")
        elif is_matched is False and conf >= 0.7:
            st.markdown(f"❌ **Соответствие нише:** mismatch ({conf:.2f}) — REALITY_CHECK_FAILED")
        elif is_matched is False:
            st.markdown(f"⚠️ **Соответствие нише:** low confidence ({conf:.2f}) — ручная проверка")

        evidence = site_reality.get("evidence") or []
        if evidence:
            st.markdown("**Цитаты с сайта:**")
            for q in evidence[:3]:
                st.markdown(f'- _"{q}"_')
```

- [ ] **Step 3: Добавить вкладку `reality_check_failed`**

Найди код, где создаются вкладки (`st.tabs([...])`), и добавь четвёртую вкладку по образцу `low_contact_quality`. Использует тот же endpoint `POST /leads/{inn}/promote` для кнопки «Promote» — endpoint уже умеет работать с любой карантинной стадией.

В фильтре по стадии используй: `stage == LeadStage.REALITY_CHECK_FAILED.value` (или эквивалент по существующему стилю).

- [ ] **Step 4: Ручная проверка**

Запусти Streamlit локально:

```bash
streamlit run frontend/streamlit_app.py
```

Проверь:
- Старая вкладка `low_contact_quality` работает (регрессии нет).
- Новая вкладка `reality_check_failed` появилась, открывается, показывает пусто (в БД пока никаких лидов с этой стадией).
- В карточке любого лида (если у него `enrichment.site_reality` уже есть — или вручную через psql добавь) — раскрывается блок «Site Reality Check».

- [ ] **Step 5: Commit**

```bash
git add frontend/
git commit -m "feat(sprint15): Streamlit Inbox -- blok Site Reality + vkladka reality_check_failed"
```

---

## Task 11: CLI dry-run script

**Files:**
- Create: `scripts/dryrun_site_reality.py`

- [ ] **Step 1: Реализовать скрипт**

Create `scripts/dryrun_site_reality.py`:

```python
"""Sprint 15: CLI dry-run Site Reality Check po odnomu ИНН.

Tsel': bystryy progon na boevykh dannykh BEZ zapisi v BD. Vyzyvaet
check_site_reality s parametrami iz BD (esli lid uzhe est') ili
peredannymi v komandnoy stroke.

Primer:
    python -m scripts.dryrun_site_reality 7707083893 --niche legal
    python -m scripts.dryrun_site_reality 5904370029  # voz'mut iz BD

Vyvod -- chitabel'nyy summary + raw JSON dlya kopirovaniya v memory.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from loguru import logger

from backend.agents.site_reality import check_site_reality
from backend.db.models import Lead
from backend.db.session import SessionLocal


def _load_from_db(inn: str) -> tuple[str, str | None, str | None] | None:
    """Vernut' (name, website, niche) iz Lead, esli on est'."""
    with SessionLocal() as s:
        lead = s.query(Lead).filter(Lead.inn == inn).one_or_none()
        if lead is None:
            return None
        contact = (lead.enrichment or {}).get("contact_search") or {}
        website = contact.get("sources_results", {}).get("perplexity", {}).get("website")
        # esli net -- voz'mi iz DaData ili http_probe (zavisit ot tvoey struktury)
        return (lead.name, website, None)  # niche peredayotsya CLI-arg'om


async def _run(inn: str, niche: str, name: str | None, website: str | None) -> None:
    if name is None or website is None:
        loaded = _load_from_db(inn)
        if loaded is None:
            logger.error("ИНН {} ne nayden v BD i ne perekryt CLI-args", inn)
            sys.exit(2)
        db_name, db_website, _ = loaded
        name = name or db_name
        website = website or db_website
    if not website:
        logger.error("website ne udalos' nayti dlya ИНН {}", inn)
        sys.exit(3)

    logger.info("Dry-run: inn={} name='{}' website={} niche={}", inn, name, website, niche)
    result = await check_site_reality(inn=inn, name=name, website=website, niche=niche)

    print("\n=== Site Reality Check result ===")
    print(json.dumps(result.to_enrichment_dict(), ensure_ascii=False, indent=2))
    print(f"\nelapsed_ms: {result.elapsed_ms}")
    print(f"skip_reason: {result.skip_reason}")
    print(f"is_matched: {result.is_matched}, confidence: {result.confidence}")
    print(f"network_type: {result.network_type}")
    if result.network_type == "branch":
        print(f"branch_of_name: {result.branch_of_name}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("inn")
    parser.add_argument("--niche", default="legal", help="niche-preset (legal/manufacturing/wholesale/services)")
    parser.add_argument("--name", default=None)
    parser.add_argument("--website", default=None)
    args = parser.parse_args()
    asyncio.run(_run(args.inn, args.niche, args.name, args.website))


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Прогнать на одном ИНН**

Run:

```bash
python -m scripts.dryrun_site_reality 5904370029 --niche legal
```

(5904370029 — АСОИК, у которого мы знаем что сайт есть и компания юр.услуги. Ожидаем `is_matched=True`, `network_type=hq`.)

Expected: непустой JSON, `skip_reason=None`.

- [ ] **Step 3: Прогнать на филиале**

Run:

```bash
python -m scripts.dryrun_site_reality {ИНН_АО_ФИЕРА} --niche wholesale --name "АО ФИЕРА" --website "https://fiera.ru"
```

Expected: `network_type=branch`, `branch_of_name="ФИЕРА"` (или похожее).

- [ ] **Step 4: Прогнать на потенциальном mismatch**

Run:

```bash
python -m scripts.dryrun_site_reality {ИНН_ЗДОРОВЫЙ_ДОМ_СЕВЕР} --niche manufacturing --name "ЗДОРОВЫЙ ДОМ-СЕВЕР" --website {ssylka_iz_DaData}
```

Expected: `is_matched=False` (или confidence низкий) — деревообработка vs реальная деятельность.

- [ ] **Step 5: Commit**

```bash
git add scripts/dryrun_site_reality.py
git commit -m "feat(sprint15): CLI dryrun_site_reality dlya progona na boevykh dannykh"
```

---

## Task 12: Прод-прогон 20+ лидов + фиксация метрик

- [ ] **Step 1: Применить миграцию на VPS**

```bash
ssh aidigitalservice 'cd /opt/ai-sdr && docker compose exec backend alembic upgrade head'
```

Expected: миграция `sprint15_reality_check_failed` применилась.

- [ ] **Step 2: Прокинуть env-переменные**

На VPS:

```bash
ssh aidigitalservice 'sudo nano /etc/ai-sdr/.env'
# dobavit':
#   SITE_REALITY_ENABLED=true
#   SITE_REALITY_CONFIDENCE_THRESHOLD=0.7
#   SITE_REALITY_MIN_SUMMARY_LEN=30
```

- [ ] **Step 3: Деплой**

```bash
ssh aidigitalservice 'cd /opt/ai-sdr && git pull && docker compose up -d --build'
```

Expected: контейнеры backend и streamlit перезапустились без ошибок.

- [ ] **Step 4: Прод-прогон через Hunter UI**

В Streamlit запусти Hunter на любой регион/нишу (50+ лидов рекомендуется для статистической значимости).

После завершения job — собери метрики из `hunter_jobs.stats` JSONB:

```sql
SELECT id, region, niche_preset, stats
FROM hunter_jobs
ORDER BY created_at DESC
LIMIT 1;
```

Sanity checks (из spec §9.4):
- `site_reality_succeeded / site_reality_called` ≥ 80%.
- `branch_detected_count` ≥ 1 (если в batch'е есть филиалы крупных компаний).
- `reality_check_failed_count` < 40% от общего объёма.

Если `reality_check_failed_count` > 40% — флипни `SITE_REALITY_ENABLED=false`, разберись с промптом, не оставляй прод в неисправном состоянии.

- [ ] **Step 5: Зафиксировать результаты в memory**

Создай файл памяти `project_sprint15_done_YYYYMMDD.md` (на день закрытия спринта) с:
- датой релиза,
- цифрами sanity-чеков,
- N branch-лидов, для которых Pain-Mapper v9.8 выдал нестандартный pitch,
- список багов, если что-то всплыло,
- Sprint 15.1 backlog (email-domain fallback + LinkColumn).

И добавь строку в MEMORY.md.

- [ ] **Step 6: Финальный коммит**

```bash
# obychno tut nichego ne kommitim -- vsё koD uzhe v glavnoy vetke.
# Esli vsplyli melkie fixy po prod-progonu -- otdel'nymi commitami.
```

---

## Self-review (закрытие плана)

**Spec coverage:**
- §1 Scope — Task 1 (стадия), 2-5 (агент), 8 (врезка), 9 (Pain-Mapper), 10 (Inbox), 11 (dry-run), 12 (прод-прогон). ✅
- §2 Архитектура — Task 6 (`final_stage_decision`), 8 (kill-switch). ✅
- §3 Промпт — Task 4 (build_prompt), Task 5a (парсер). ✅
- §4 Pain-Mapper — Task 9. ✅
- §5 Streamlit — Task 10. ✅
- §6 Миграция — Task 1. ✅
- §7 Конфиг — Task 8 (settings). ✅
- §8 Telemetry — Task 8 (HunterStats). ✅
- §9 Тестирование — все таски содержат тесты + Task 7 (golden), Task 11 (dry-run), Task 12 (прод-прогон). ✅
- §10 Деплой — Task 12. ✅
- §11 Последовательность — соответствует. ✅
- §12 Открытые вопросы — все решены в spec и отражены в коде/тестах. ✅

**Placeholder scan:** прошёл. В Task 8b есть один `pytest.skip` — он намеренный, как структурный комментарий для исполнителя; в Step 8 того же таска явная инструкция «замени `pytest.skip` на реальные тесты».

**Type consistency:** `SiteRealityResult` создаётся одинаково везде (Task 2 → 5a → 5b → 6 → 7). `final_stage_decision` сигнатура совпадает в Task 6 и тестах. `check_site_reality` kwargs совпадают (`inn`, `name`, `website`, `niche`).
