# Hunter Contact Enrichment Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Hunter сам ищет email компании по цепочке каналов (DaData → 2ГИС → hh.ru → Perplexity → http_probe), классифицирует email по качеству, не сохраняет лидов без email, а info@-лиды кладёт в карантин (LOW_CONTACT_QUALITY).

**Architecture:** Чистая функция-классификатор email + изолированный 2ГИС source-модуль + оркестратор contact_finder (без БД, dict→dataclass). Hunter runner вызывает оркестратор после ICP-фильтра и решает судьбу лида по результату. Новая стадия LeadStage.LOW_CONTACT_QUALITY + миграция enum. UI-карантин + promote-endpoint.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy + Postgres (enum lead_stage), httpx (async), Alembic, pytest, Streamlit, OpenRouter (Perplexity Sonar).

**Spec:** `docs/superpowers/specs/2026-05-27-hunter-contact-enrichment-design.md`

---

## File Structure

```
backend/agents/hunter/email_classifier.py   НОВОЕ: чистая классификация email (без I/O)
backend/sources/two_gis.py                   НОВОЕ: парсер публичного 2ГИС catalog API
backend/agents/hunter/contact_finder.py      НОВОЕ: оркестратор цепочки (dict → ContactSearchResult)
backend/sources/llm_contact_search.py        ПРАВКА: + _verify_inn_on_page, дневной лимит
backend/db/models.py                         ПРАВКА: + LeadStage.LOW_CONTACT_QUALITY
alembic/versions/<hash>_low_contact_quality.py НОВОЕ: миграция enum
backend/agents/hunter/runner.py              ПРАВКА: HunterStats новые поля, врезка в _process_one, _upsert_lead target_stage
backend/api/leads.py (или аналог)            ПРАВКА: POST /api/leads/{inn}/promote
streamlit_app/... (Inbox + Hunter таб)       ПРАВКА: фильтр карантина, бейдж, кнопки

tests/test_email_classifier.py               НОВОЕ
tests/test_two_gis.py                        НОВОЕ
tests/test_contact_finder.py                 НОВОЕ
tests/test_llm_contact_verify.py             НОВОЕ
tests/test_hunter_contact_enrichment.py      НОВОЕ (врезка + upsert + stage)
tests/test_promote_endpoint.py               НОВОЕ
```

**Порядок реализации:** снизу вверх по зависимостям. Сначала чистые функции (классификатор), потом источники (2ГИС, Perplexity-валидация), потом оркестратор, потом врезка в Hunter, потом миграция БД, потом API + UI. Каждая задача自-contained и коммитится отдельно.

---

## Task 1: Email-Classifier (чистая функция)

**Files:**
- Create: `backend/agents/hunter/email_classifier.py`
- Test: `tests/test_email_classifier.py`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_email_classifier.py
import pytest
from backend.agents.hunter.email_classifier import classify_email, classify_all, EmailClass


@pytest.mark.parametrize("email,expected_class,expected_score", [
    ("petrov@company.ru", EmailClass.PERSONAL, 100),
    ("s.ivanov@company.ru", EmailClass.PERSONAL, 100),
    ("ivanov_s@company.ru", EmailClass.PERSONAL, 100),
    ("ceo@company.ru", EmailClass.EXECUTIVE, 80),
    ("director@company.ru", EmailClass.EXECUTIVE, 80),
    ("founder@company.ru", EmailClass.EXECUTIVE, 80),
    ("sales@company.ru", EmailClass.ROLE_WARM, 50),
    ("office@company.ru", EmailClass.ROLE_WARM, 50),
    ("info@company.ru", EmailClass.ROLE_COLD, 20),
    ("contact@company.ru", EmailClass.ROLE_COLD, 20),
    ("support@company.ru", EmailClass.ROLE_COLD, 20),
    ("noreply@company.ru", EmailClass.NOREPLY, 0),
    ("no-reply@company.ru", EmailClass.NOREPLY, 0),
    ("newsletter@company.ru", EmailClass.NOREPLY, 0),
    # edge cases
    ("ivanov_sales@company.ru", EmailClass.PERSONAL, 100),  # имя приоритетнее роли
    ("a@company.ru", EmailClass.ROLE_COLD, 20),             # 1 символ
    ("12345@company.ru", EmailClass.ROLE_COLD, 20),         # цифры в начале
])
def test_classify_email(email, expected_class, expected_score):
    res = classify_email(email)
    assert res.email_class == expected_class
    assert res.score == expected_score


def test_is_public_provider():
    assert classify_email("ivanov@gmail.com").is_public_provider is True
    assert classify_email("ivanov@yandex.ru").is_public_provider is True
    assert classify_email("ivanov@company.ru").is_public_provider is False


def test_classify_all_picks_best_and_drops_noreply():
    emails = ["info@company.ru", "noreply@company.ru", "s.ivanov@company.ru", "sales@company.ru"]
    res = classify_all(emails)
    assert res.chosen_email == "s.ivanov@company.ru"   # personal score=100
    assert res.chosen_class == EmailClass.PERSONAL
    # noreply отброшен, остальные разложены
    assert "noreply@company.ru" not in res.classified[EmailClass.ROLE_COLD]
    assert "info@company.ru" in res.classified[EmailClass.ROLE_COLD]


def test_classify_all_prefers_corporate_over_public_at_equal_score():
    res = classify_all(["ivanov@gmail.com", "petrov@company.ru"])
    assert res.chosen_email == "petrov@company.ru"   # оба personal, но corporate выше


def test_classify_all_empty_returns_none():
    res = classify_all([])
    assert res.chosen_email is None
    assert res.chosen_class is None
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && .venv/bin/pytest tests/test_email_classifier.py -v`
Expected: FAIL — `ModuleNotFoundError: backend.agents.hunter.email_classifier`

- [ ] **Step 3: Реализовать классификатор**

```python
# backend/agents/hunter/email_classifier.py
"""Классификация email по качеству контакта для Hunter (Sprint 14).

Чистые функции, без I/O. personal/executive — пишем сразу; role_cold — карантин.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum


class EmailClass(str, Enum):
    PERSONAL = "personal"
    EXECUTIVE = "executive"
    ROLE_WARM = "role_warm"
    ROLE_COLD = "role_cold"
    NOREPLY = "noreply"


CLASS_SCORE = {
    EmailClass.PERSONAL: 100,
    EmailClass.EXECUTIVE: 80,
    EmailClass.ROLE_WARM: 50,
    EmailClass.ROLE_COLD: 20,
    EmailClass.NOREPLY: 0,
}

EXECUTIVE_TOKENS = ("ceo", "director", "gendir", "gd", "founder", "owner",
                    "boss", "head", "rukovoditel", "dir")
ROLE_WARM_TOKENS = ("sales", "partners", "partner", "business", "b2b",
                    "manager", "office", "clients", "client", "dogovor")
ROLE_COLD_TOKENS = ("info", "mail", "contact", "contacts", "hello", "feedback",
                    "support", "help", "welcome", "secretary", "reception")
NOREPLY_TOKENS = ("noreply", "no-reply", "donotreply", "do-not-reply",
                  "notification", "notifications", "news", "newsletter",
                  "auto", "robot")

PUBLIC_PROVIDERS = ("gmail.com", "yandex.ru", "ya.ru", "mail.ru", "bk.ru",
                    "inbox.ru", "list.ru", "rambler.ru", "outlook.com", "hotmail.com")

# Имя/фамилия: только буквы, опционально один разделитель (. или _).
_PERSONAL_RE = re.compile(r"^[a-z]+[._]?[a-z]*$")


@dataclass
class EmailClassification:
    email: str
    email_class: EmailClass
    score: int
    is_public_provider: bool


@dataclass
class ClassifyAllResult:
    chosen_email: str | None = None
    chosen_class: EmailClass | None = None
    chosen_score: int = 0
    chosen_is_public_provider: bool = False
    classified: dict[EmailClass, list[str]] = field(default_factory=dict)


def _local_and_domain(email: str) -> tuple[str, str]:
    low = email.strip().lower()
    local, _, domain = low.partition("@")
    return local, domain


def classify_email(email: str) -> EmailClassification:
    local, domain = _local_and_domain(email)
    is_public = domain in PUBLIC_PROVIDERS

    # noreply — высший приоритет проверки (отбрасывается на этапе classify_all)
    if any(tok in local for tok in NOREPLY_TOKENS):
        cls = EmailClass.NOREPLY
    # имя/фамилия приоритетнее роли (ivanov_sales → personal)
    elif _PERSONAL_RE.match(local) and not local.isdigit() and len(local) >= 3 \
            and not any(local == t or local.startswith(t) for t in ROLE_COLD_TOKENS + ROLE_WARM_TOKENS):
        cls = EmailClass.PERSONAL
    elif any(_token_match(local, t) for t in EXECUTIVE_TOKENS):
        cls = EmailClass.EXECUTIVE
    elif any(_token_match(local, t) for t in ROLE_WARM_TOKENS):
        cls = EmailClass.ROLE_WARM
    elif _PERSONAL_RE.match(local) and len(local) >= 3 and not local.isdigit():
        cls = EmailClass.PERSONAL
    else:
        cls = EmailClass.ROLE_COLD

    return EmailClassification(
        email=email.strip().lower(),
        email_class=cls,
        score=CLASS_SCORE[cls],
        is_public_provider=is_public,
    )


def _token_match(local: str, token: str) -> bool:
    """Токен встречается как целое слово или с разделителем (sales, sales.msk, info1 — нет)."""
    return local == token or local.startswith(token + ".") or local.startswith(token + "_") \
        or local.startswith(token + "-") or local.endswith("." + token) or local.endswith("_" + token)


def classify_all(emails: list[str]) -> ClassifyAllResult:
    seen: set[str] = set()
    classifications: list[EmailClassification] = []
    for e in emails:
        norm = e.strip().lower()
        if not norm or "@" not in norm or norm in seen:
            continue
        seen.add(norm)
        classifications.append(classify_email(norm))

    result = ClassifyAllResult(classified={c: [] for c in EmailClass})
    for c in classifications:
        result.classified[c.email_class].append(c.email)

    # кандидаты на chosen: всё кроме noreply
    candidates = [c for c in classifications if c.email_class != EmailClass.NOREPLY]
    if not candidates:
        return result

    # сорт: score↓, затем corporate (is_public_provider=False) выше
    candidates.sort(key=lambda c: (-c.score, c.is_public_provider))
    best = candidates[0]
    result.chosen_email = best.email
    result.chosen_class = best.email_class
    result.chosen_score = best.score
    result.chosen_is_public_provider = best.is_public_provider
    return result
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_email_classifier.py -v`
Expected: PASS (все параметры + 4 отдельных теста)

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/hunter/email_classifier.py tests/test_email_classifier.py
git commit -m "feat(sprint14): email_classifier - klassifikatsiya email po kachestvu"
```

---

## Task 2: 2ГИС source — парсинг ответа (без сети)

Сначала чистый парсинг JSON-фикстуры, потом (Task 3) сетевая обвязка. Разделяем, чтобы парсинг тестировался без интернета.

**Files:**
- Create: `backend/sources/two_gis.py`
- Test: `tests/test_two_gis.py`

- [ ] **Step 1: Написать падающий тест на парсинг**

```python
# tests/test_two_gis.py
from backend.sources.two_gis import parse_items, TwoGisResult

# Урезанная фикстура реальной структуры ответа catalog.api.2gis.com/3.0/items
FIXTURE = {
    "result": {
        "items": [
            {
                "org": {"name": "ООО Ромашка", "inn": "6600000001"},
                "contact_groups": [
                    {"contacts": [
                        {"type": "phone", "value": "+7 343 200-00-00"},
                        {"type": "email", "value": "s.ivanov@romashka.ru"},
                        {"type": "email", "value": "info@romashka.ru"},
                        {"type": "website", "url": "https://romashka.ru"},
                        {"type": "vkontakte", "url": "https://vk.com/romashka"},
                    ]}
                ],
                "rubrics": [{"name": "Мебель"}],
            }
        ]
    }
}


def test_parse_items_matches_inn():
    res = parse_items(FIXTURE, target_inn="6600000001")
    assert res.found is True
    assert res.inn_verified is True
    assert res.website == "https://romashka.ru"
    assert "s.ivanov@romashka.ru" in res.emails
    assert "info@romashka.ru" in res.emails
    assert res.phones == ["+7 343 200-00-00"]
    assert res.socials.get("vkontakte") == "https://vk.com/romashka"
    assert res.rubrics == ["Мебель"]


def test_parse_items_inn_mismatch_not_verified():
    # тёзка: другой ИНН → не берём
    res = parse_items(FIXTURE, target_inn="9999999999")
    assert res.inn_verified is False
    assert res.emails == []     # контакты не берём при несовпадении ИНН


def test_parse_items_empty():
    res = parse_items({"result": {"items": []}}, target_inn="6600000001")
    assert res.found is False
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_two_gis.py -v`
Expected: FAIL — `ModuleNotFoundError: backend.sources.two_gis`

- [ ] **Step 3: Реализовать парсинг + dataclass**

```python
# backend/sources/two_gis.py
"""2ГИС — парсер публичного catalog API (без подписки DataAPI Plus).

Эндпоинт фронта 2ГИС: catalog.api.2gis.com/3.0/items. Ключ — публичный из их
JS-bundle, ротируется; override через .env TWO_GIS_KEY. Защита от тёзок: берём
карточку только при совпадении org.inn с целевым ИНН.

Анти-бан: 1 RPS, ротация User-Agent, backoff на 429, fail-soft на 403.
Socials сохраняем, но в outreach не пишем (backlog Sprint 15).
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.config import settings

CATALOG_URL = "https://catalog.api.2gis.com/3.0/items"
# Публичный ключ фронта 2ГИС. При 401/403 — обновить из JS-bundle сайта 2gis.ru.
DEFAULT_PUBLIC_KEY = "rubnkbk3309"  # PLACEHOLDER: заменить актуальным на этапе manual-test
FIELDS = "items.contact_groups,items.org,items.point,items.address_name,items.rubrics"
PAGE_SIZE = 5
RPS_DELAY_S = 1.0
MAX_RETRIES = 3

# KLADR region → 2ГИС region_id (статично для наших регионов)
KLADR_TO_REGION_ID = {
    "7700000000000": 32,   # Москва
    "5900000000000": 38,   # Пермский край
    "6600000000000": 54,   # Свердловская область
}

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0 Safari/537.36",
]

_SOCIAL_TYPES = ("vkontakte", "telegram", "instagram", "facebook", "ok", "youtube")


@dataclass
class TwoGisResult:
    fetched_at: str
    found: bool = False
    inn_verified: bool = False
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    director_name: str | None = None
    rubrics: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_items(payload: dict[str, Any], target_inn: str) -> TwoGisResult:
    """Распарсить ответ catalog API. Контакты берём только при совпадении ИНН."""
    result = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
    items = ((payload.get("result") or {}).get("items")) or []
    if not items:
        return result

    # Ищем карточку с совпадающим ИНН
    chosen = None
    for it in items:
        org = it.get("org") or {}
        if str(org.get("inn") or "") == str(target_inn):
            chosen = it
            break
    if chosen is None:
        # нашлось что-то, но ИНН не совпал — тёзка
        result.found = True
        result.inn_verified = False
        return result

    result.found = True
    result.inn_verified = True
    org = chosen.get("org") or {}
    result.director_name = org.get("display_name") or None
    result.rubrics = [r.get("name") for r in (chosen.get("rubrics") or []) if r.get("name")]

    for group in chosen.get("contact_groups") or []:
        for c in group.get("contacts") or []:
            ctype = (c.get("type") or "").lower()
            value = c.get("value") or c.get("url")
            if not value:
                continue
            if ctype == "phone" and value not in result.phones:
                result.phones.append(value)
            elif ctype == "email" and value not in result.emails:
                result.emails.append(value.lower())
            elif ctype == "website" and not result.website:
                result.website = value
            elif ctype in _SOCIAL_TYPES:
                result.socials.setdefault(ctype, value)
    return result


async def lookup(inn: str, name: str, region_kladr: str | None = None) -> TwoGisResult:
    """Найти карточку компании в 2ГИС. Сначала по ИНН, потом по name+region.

    Никогда не бросает наружу — всё в result.error.
    """
    key = getattr(settings, "two_gis_key", None) or DEFAULT_PUBLIC_KEY
    region_id = KLADR_TO_REGION_ID.get(region_kladr or "")

    # 1) поиск по ИНН
    res = await _query(inn, key, region_id, target_inn=inn)
    if res.inn_verified:
        return res
    # 2) поиск по name (если по ИНН не сматчилось)
    if name:
        res2 = await _query(name, key, region_id, target_inn=inn)
        if res2.inn_verified:
            return res2
        # вернём первый непустой результат для телеметрии
        return res2 if res2.found else res
    return res


async def _query(q: str, key: str, region_id: int | None, target_inn: str) -> TwoGisResult:
    params = {"q": q, "key": key, "fields": FIELDS, "page_size": PAGE_SIZE}
    if region_id is not None:
        params["region_id"] = region_id
    headers = {"User-Agent": random.choice(USER_AGENTS), "Accept": "application/json"}

    for attempt in range(MAX_RETRIES):
        await asyncio.sleep(RPS_DELAY_S)
        try:
            async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
                resp = await client.get(CATALOG_URL, params=params)
            if resp.status_code == 429:
                backoff = 2 ** attempt
                logger.warning("2gis 429, backoff {}s (attempt {})", backoff, attempt + 1)
                await asyncio.sleep(backoff)
                continue
            if resp.status_code in (401, 403):
                r = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
                r.error = "2gis_blocked"  # возможно ключ протух — обновить из JS
                logger.warning("2gis {} — возможно ключ протух", resp.status_code)
                return r
            resp.raise_for_status()
            return parse_items(resp.json(), target_inn=target_inn)
        except httpx.HTTPError as e:
            r = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
            r.error = f"{type(e).__name__}: {e}"
            logger.warning("2gis fetch failed for {!r}: {}", q, e)
            return r
    r = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
    r.error = "429_exhausted"
    return r
```

Примечание для исполнителя: `settings.two_gis_key` может не существовать в `backend/core/config.py` — `getattr(..., None)` это страхует. Реальный публичный ключ подставляется на этапе manual-test (Task 9).

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_two_gis.py -v`
Expected: PASS (3 теста)

- [ ] **Step 5: Коммит**

```bash
git add backend/sources/two_gis.py tests/test_two_gis.py
git commit -m "feat(sprint14): 2gis source - parsing kartochki + zashchita ot tezok po INN"
```

---

## Task 3: Perplexity — валидация verified_via

**Files:**
- Modify: `backend/sources/llm_contact_search.py`
- Test: `tests/test_llm_contact_verify.py`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_llm_contact_verify.py
import pytest
from backend.sources.llm_contact_search import _inn_on_page


def test_inn_on_page_present():
    html = "<footer>ООО Ромашка, ИНН 6600000001, ОГРН ...</footer>"
    assert _inn_on_page(html, "6600000001") is True


def test_inn_on_page_absent():
    html = "<footer>ООО Ромашка, ОГРН 123</footer>"
    assert _inn_on_page(html, "6600000001") is False


def test_inn_on_page_other_inn():
    html = "<footer>ИНН 9999999999</footer>"
    assert _inn_on_page(html, "6600000001") is False
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_llm_contact_verify.py -v`
Expected: FAIL — `ImportError: cannot import name '_inn_on_page'`

- [ ] **Step 3: Добавить функцию проверки ИНН в llm_contact_search.py**

В `backend/sources/llm_contact_search.py`, после блока `_parse_json` (после строки 122), добавить:

```python
def _inn_on_page(html: str, inn: str) -> bool:
    """ИНН встречается на странице буквальным substring (страховка от выдуманных контактов)."""
    return inn in (html or "")


async def verify_via_url(verified_via: str | None, inn: str) -> bool:
    """Скачать verified_via URL и проверить, что ИНН реально на странице.

    Никогда не бросает: ошибка сети → False (не верим непроверенному).
    """
    if not verified_via:
        return False
    import httpx
    try:
        async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
            resp = await client.get(verified_via)
            return _inn_on_page(resp.text, inn)
    except httpx.HTTPError:
        return False
```

Затем в `search_contacts`, после строки `result.notes = parsed.get("notes") or None` (строка 156), добавить постпроверку:

```python
    # Постпроверка: ИНН реально на verified_via? Иначе не доверяем (страховка от тёзок/выдумок).
    if result.found and result.confidence in ("high", "medium"):
        if not await verify_via_url(result.verified_via, inn):
            logger.info("perplexity: ИНН {} НЕ найден на {}, понижаю", inn, result.verified_via)
            result.confidence = "low"
            result.found = False
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_llm_contact_verify.py -v`
Expected: PASS (3 теста)

- [ ] **Step 5: Коммит**

```bash
git add backend/sources/llm_contact_search.py tests/test_llm_contact_verify.py
git commit -m "feat(sprint14): perplexity - validatsiya verified_via po INN na stranitse"
```

---

## Task 4: Contact-Finder оркестратор

**Files:**
- Create: `backend/agents/hunter/contact_finder.py`
- Test: `tests/test_contact_finder.py`

- [ ] **Step 1: Написать падающий тест (8 сценариев через моки)**

```python
# tests/test_contact_finder.py
import pytest
from unittest.mock import AsyncMock, patch

from backend.agents.hunter.contact_finder import find_contacts, ContactSearchResult
from backend.sources.two_gis import TwoGisResult
from backend.sources.hh_ru import HhRuResult
from backend.sources.http_probe import HttpProbeResult


def _now(): return "2026-05-27T00:00:00+00:00"


@pytest.mark.asyncio
async def test_email_from_dadata_short_circuits():
    # DaData дал живой личный email — каналы не зовём
    res = await find_contacts(inn="6600000001", name="ООО Ромашка", okved="31.0",
                              region_kladr="6600000000000",
                              website_from_dadata=None,
                              emails_from_dadata=["s.ivanov@romashka.ru"])
    assert res.chosen_email == "s.ivanov@romashka.ru"
    assert res.is_low_quality is False
    assert res.email_source == "dadata"


@pytest.mark.asyncio
async def test_email_from_2gis():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://romashka.ru", emails=["petrov@romashka.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=tg)):
        res = await find_contacts(inn="6600000001", name="ООО Ромашка", okved="31.0",
                                  region_kladr="6600000000000",
                                  website_from_dadata=None, emails_from_dadata=[])
    assert res.chosen_email == "petrov@romashka.ru"
    assert res.email_source == "2gis"
    assert res.website == "https://romashka.ru"


@pytest.mark.asyncio
async def test_info_email_marked_low_quality():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://x.ru", emails=["info@x.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup",
               new=AsyncMock(return_value=tg)):
        res = await find_contacts(inn="6600000002", name="ООО Икс", okved="31.0",
                                  region_kladr="6600000000000",
                                  website_from_dadata=None, emails_from_dadata=[])
    assert res.chosen_email == "info@x.ru"
    assert res.is_low_quality is True


@pytest.mark.asyncio
async def test_all_channels_dry_returns_none():
    tg = TwoGisResult(fetched_at=_now(), found=False)
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="")
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup", new=AsyncMock(return_value=tg)), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.llm_contact_search.search_contacts", new=AsyncMock(return_value=_empty_perplexity())), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = await find_contacts(inn="6600000003", name="ООО Пусто", okved="31.0",
                                  region_kladr="6600000000000",
                                  website_from_dadata=None, emails_from_dadata=[])
    assert res.chosen_email is None
    assert res.skip_reason in ("all_channels_dry", "no_website", "no_emails_on_site")


@pytest.mark.asyncio
async def test_http_probe_used_when_website_found():
    tg = TwoGisResult(fetched_at=_now(), found=True, inn_verified=True,
                      website="https://probe-me.ru", emails=[])  # 2ГИС дал сайт, но не email
    hh = HhRuResult(fetched_at=_now())
    probe = HttpProbeResult(fetched_at=_now(), base_url="https://probe-me.ru",
                            emails=["a.sidorov@probe-me.ru"])
    with patch("backend.agents.hunter.contact_finder.two_gis.lookup", new=AsyncMock(return_value=tg)), \
         patch("backend.agents.hunter.contact_finder.hh_ru.find_sales_vacancies", new=AsyncMock(return_value=hh)), \
         patch("backend.agents.hunter.contact_finder.http_probe.probe", new=AsyncMock(return_value=probe)):
        res = await find_contacts(inn="6600000004", name="ООО Проба", okved="31.0",
                                  region_kladr="6600000000000",
                                  website_from_dadata=None, emails_from_dadata=[])
    assert res.chosen_email == "a.sidorov@probe-me.ru"
    assert res.email_source == "http_probe"


def _empty_perplexity():
    from backend.sources.llm_contact_search import ContactSearchResult as PResult
    return PResult(inn="x", name="x", found=False)
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_contact_finder.py -v`
Expected: FAIL — `ModuleNotFoundError: backend.agents.hunter.contact_finder`

- [ ] **Step 3: Реализовать оркестратор**

```python
# backend/agents/hunter/contact_finder.py
"""Оркестратор поиска контактов для Hunter (Sprint 14).

Цепочка (последовательно, fail-soft, short-circuit на personal/executive):
  DaData emails → 2ГИС → hh.ru (website) → Perplexity → http_probe(website)
Без БД: принимает данные лида, возвращает ContactSearchResult. Hunter сам решает,
что делать (DROP / DISCOVERED / LOW_CONTACT_QUALITY).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from loguru import logger

from backend.agents.hunter.email_classifier import EmailClass, classify_all
from backend.sources import http_probe, llm_contact_search, two_gis
from backend.sources import hh_ru

# Классы, при которых сразу прекращаем поиск (достаточно хорошо)
_GOOD_ENOUGH = (EmailClass.PERSONAL, EmailClass.EXECUTIVE)


@dataclass
class ContactSearchResult:
    inn: str
    chosen_email: str | None = None
    chosen_class: EmailClass | None = None
    chosen_score: int = 0
    is_low_quality: bool = False
    is_public_provider: bool = False
    email_source: str | None = None        # dadata / 2gis / perplexity / http_probe
    website: str | None = None
    chosen_phone: str | None = None
    skip_reason: str | None = None          # если chosen_email is None
    elapsed_ms: int = 0
    sources_tried: list[str] = field(default_factory=list)
    sources_results: dict[str, Any] = field(default_factory=dict)

    def to_enrichment_dict(self) -> dict[str, Any]:
        return {
            "chosen_email_class": self.chosen_class.value if self.chosen_class else None,
            "chosen_email_score": self.chosen_score,
            "is_public_provider": self.is_public_provider,
            "email_source": self.email_source,
            "sources_tried": self.sources_tried,
            "sources_results": self.sources_results,
        }


def _emails_from_dadata_raw(emails_raw: list) -> list[str]:
    out = []
    for e in emails_raw or []:
        v = e.get("value") if isinstance(e, dict) else e
        if v:
            out.append(v)
    return out


async def find_contacts(
    inn: str,
    name: str,
    okved: str | None,
    region_kladr: str | None,
    website_from_dadata: str | None,
    emails_from_dadata: list,
) -> ContactSearchResult:
    started = time.monotonic()
    res = ContactSearchResult(inn=inn)
    all_emails: list[str] = []
    website = website_from_dadata
    phone: str | None = None

    # --- 1. DaData emails ---
    res.sources_tried.append("dadata")
    dd_emails = _emails_from_dadata_raw(emails_from_dadata)
    res.sources_results["dadata"] = {"website": website_from_dadata, "emails": dd_emails}
    all_emails.extend(dd_emails)
    if _try_finish(res, all_emails, website, phone, source="dadata", started=started):
        return res

    # --- 2. 2ГИС ---
    res.sources_tried.append("2gis")
    try:
        tg = await two_gis.lookup(inn, name, region_kladr)
        res.sources_results["2gis"] = tg.to_dict()
        if tg.inn_verified:
            all_emails.extend(tg.emails)
            website = website or tg.website
            phone = phone or (tg.phones[0] if tg.phones else None)
    except Exception:
        logger.exception("contact_finder: 2gis упал для {}", inn)
        res.sources_results["2gis"] = {"error": "exception"}
    if _try_finish(res, all_emails, website, phone, source="2gis", started=started):
        return res

    # --- 3. hh.ru (только website) ---
    res.sources_tried.append("hh_ru")
    try:
        hh = await hh_ru.find_sales_vacancies(name=name)
        res.sources_results["hh_ru"] = {"website": hh.employer_site_url}
        website = website or hh.employer_site_url
    except Exception:
        logger.exception("contact_finder: hh.ru упал для {}", inn)
        res.sources_results["hh_ru"] = {"error": "exception"}

    # --- 4. Perplexity (только если website ещё нет ИЛИ emails пусты) ---
    if not website or not all_emails:
        res.sources_tried.append("perplexity")
        try:
            p = await llm_contact_search.search_contacts(inn, name, okved)
            res.sources_results["perplexity"] = p.to_dict()
            if p.found:
                if p.email:
                    all_emails.append(p.email)
                website = website or p.website
                phone = phone or p.phone
        except Exception:
            logger.exception("contact_finder: perplexity упал для {}", inn)
            res.sources_results["perplexity"] = {"error": "exception"}
    else:
        res.sources_results["perplexity"] = {"skipped": True, "reason": "found_earlier"}
    if _try_finish(res, all_emails, website, phone, source="perplexity", started=started):
        return res

    # --- 5. http_probe(website) ---
    if website:
        res.sources_tried.append("http_probe")
        try:
            probe = await http_probe.probe(website)
            res.sources_results["http_probe"] = {"emails": probe.emails, "phones": probe.phones}
            all_emails.extend(probe.emails)
            phone = phone or (probe.phones[0] if probe.phones else None)
        except Exception:
            logger.exception("contact_finder: http_probe упал для {}", inn)
            res.sources_results["http_probe"] = {"error": "exception"}

    # финальное решение
    res.website = website
    res.chosen_phone = phone
    _finalize(res, all_emails, source="http_probe")
    if res.chosen_email is None:
        res.skip_reason = _skip_reason(website, all_emails)
    res.elapsed_ms = int((time.monotonic() - started) * 1000)
    return res


def _try_finish(res, all_emails, website, phone, source, started) -> bool:
    """Если уже нашли personal/executive — финализируем и сигналим стоп."""
    cls = classify_all(all_emails)
    if cls.chosen_email and cls.chosen_class in _GOOD_ENOUGH:
        res.website = website
        res.chosen_phone = phone
        _apply(res, cls, source)
        res.elapsed_ms = int((time.monotonic() - started) * 1000)
        return True
    return False


def _finalize(res, all_emails, source) -> None:
    cls = classify_all(all_emails)
    if cls.chosen_email:
        _apply(res, cls, source)


def _apply(res, cls, source) -> None:
    res.chosen_email = cls.chosen_email
    res.chosen_class = cls.chosen_class
    res.chosen_score = cls.chosen_score
    res.is_public_provider = cls.chosen_is_public_provider
    res.email_source = source
    # низкое качество: role_cold, или public_provider при классе ниже executive
    res.is_low_quality = (
        cls.chosen_class == EmailClass.ROLE_COLD
        or (cls.chosen_is_public_provider and cls.chosen_score < 80)
    )


def _skip_reason(website, all_emails) -> str:
    if not website:
        return "no_website"
    if not all_emails:
        return "no_emails_on_site"
    return "all_channels_dry"
```

Примечание для исполнителя: `email_source` в `_try_finish`/`_finalize` ставится в момент финализации, но фактический источник email мог быть раньше по цепочке. Для Sprint 14 этого приближения достаточно (телеметрия источников приблизительная). Тест `test_email_from_2gis` ожидает `email_source == "2gis"` потому что финализация происходит сразу после шага 2ГИС.

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_contact_finder.py -v`
Expected: PASS (5 тестов)

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/hunter/contact_finder.py tests/test_contact_finder.py
git commit -m "feat(sprint14): contact_finder - tsepochka poiska email s short-circuit"
```

---

## Task 5: Миграция БД — LeadStage.LOW_CONTACT_QUALITY

**Files:**
- Modify: `backend/db/models.py:48-60` (добавить значение enum)
- Create: `alembic/versions/<hash>_low_contact_quality.py`

- [ ] **Step 1: Добавить значение в enum модели**

В `backend/db/models.py`, в класс `LeadStage` (после строки 49 `REJECTED_BY_ICP`), добавить:

```python
    LOW_CONTACT_QUALITY = "low_contact_quality"  # Найден, но email мусорный (info@) — карантин
```

- [ ] **Step 2: Сгенерировать миграцию**

Run: `.venv/bin/alembic revision -m "add low_contact_quality to lead_stage enum"`
Expected: создан новый файл в `alembic/versions/`

- [ ] **Step 3: Заполнить миграцию (ALTER TYPE ... ADD VALUE)**

В созданном файле:

```python
def upgrade() -> None:
    # Postgres: ADD VALUE нельзя в транзакции в старых версиях; autocommit-блок.
    op.execute("ALTER TYPE lead_stage ADD VALUE IF NOT EXISTS 'low_contact_quality'")


def downgrade() -> None:
    # Удаление значения enum в Postgres не поддерживается штатно — no-op.
    pass
```

Примечание: если Alembic оборачивает в транзакцию и падает с "ALTER TYPE ... ADD VALUE cannot run inside a transaction block", добавить в начало файла `from alembic import op` и в upgrade использовать `with op.get_context().autocommit_block():`.

- [ ] **Step 4: Применить миграцию локально**

Run: `.venv/bin/alembic upgrade head`
Expected: миграция применена без ошибок. Проверка: `.venv/bin/python -c "from backend.db.models import LeadStage; print(LeadStage.LOW_CONTACT_QUALITY.value)"` → `low_contact_quality`

- [ ] **Step 5: Коммит**

```bash
git add backend/db/models.py alembic/versions/
git commit -m "feat(sprint14): migratsiya - stadiya low_contact_quality v lead_stage enum"
```

---

## Task 6: Hunter runner — HunterStats новые поля

**Files:**
- Modify: `backend/agents/hunter/runner.py:62-73`
- Test: `tests/test_hunter_contact_enrichment.py`

- [ ] **Step 1: Написать падающий тест на новые поля**

```python
# tests/test_hunter_contact_enrichment.py
from backend.agents.hunter.runner import HunterStats


def test_hunter_stats_has_contact_fields():
    s = HunterStats()
    assert s.no_email_skipped == 0
    assert s.low_contact_quality == 0
    assert isinstance(s.no_email_reasons, dict)
    assert isinstance(s.email_sources, dict)
    assert s.perplexity_calls == 0


def test_hunter_stats_add_no_email_reason():
    s = HunterStats()
    s.add_no_email_reason("no_website")
    s.add_no_email_reason("no_website")
    assert s.no_email_reasons["no_website"] == 2
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py -v`
Expected: FAIL — `AttributeError: 'HunterStats' object has no attribute 'no_email_skipped'`

- [ ] **Step 3: Расширить HunterStats**

В `backend/agents/hunter/runner.py`, в `@dataclass class HunterStats` (после строки 70 `rejection_reasons`), добавить поля и метод:

```python
    no_email_skipped: int = 0
    low_contact_quality: int = 0
    no_email_reasons: dict[str, int] = field(default_factory=dict)
    email_sources: dict[str, int] = field(default_factory=dict)
    contact_search_total_ms: int = 0
    perplexity_calls: int = 0

    def add_no_email_reason(self, reason: str) -> None:
        self.no_email_reasons[reason] = self.no_email_reasons.get(reason, 0) + 1

    def add_email_source(self, source: str) -> None:
        self.email_sources[source] = self.email_sources.get(source, 0) + 1
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py -v`
Expected: PASS (2 теста)

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/hunter/runner.py tests/test_hunter_contact_enrichment.py
git commit -m "feat(sprint14): HunterStats - polya telemetrii poiska email"
```

---

## Task 7: Hunter runner — _upsert_lead target_stage + contact_search_blob

**Files:**
- Modify: `backend/agents/hunter/runner.py:315` (`_upsert_lead`)
- Test: `tests/test_hunter_contact_enrichment.py` (дополняем)

- [ ] **Step 1: Прочитать текущий _upsert_lead целиком**

Run: `.venv/bin/python -c "import inspect; from backend.agents.hunter import runner; print(inspect.getsource(runner._upsert_lead))"`
Expected: видим текущую сигнатуру и тело (строки 315–430).

- [ ] **Step 2: Написать падающий тест на target_stage**

Добавить в `tests/test_hunter_contact_enrichment.py`:

```python
import inspect
from backend.agents.hunter import runner


def test_upsert_lead_accepts_target_stage_and_blob():
    sig = inspect.signature(runner._upsert_lead)
    assert "target_stage" in sig.parameters
    assert "contact_search_blob" in sig.parameters
```

- [ ] **Step 3: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py::test_upsert_lead_accepts_target_stage_and_blob -v`
Expected: FAIL — assert "target_stage" in sig.parameters

- [ ] **Step 4: Добавить параметры в _upsert_lead**

В сигнатуру `_upsert_lead` (строка 315) добавить два параметра с дефолтами (чтобы не сломать существующие вызовы):

```python
def _upsert_lead(
    lead: dict[str, Any],
    decision: FilterDecision,
    features: dict[str, bool] | None,
    job_id: uuid.UUID | None = None,
    target_stage: "LeadStage | None" = None,
    contact_search_blob: dict[str, Any] | None = None,
) -> None:
```

Внутри функции, где вычисляется `target_stage` (строка 326 `target_stage = LeadStage.DISCOVERED if decision.passed else LeadStage.REJECTED_BY_ICP`), заменить на учёт переданного значения:

```python
    if target_stage is None:
        target_stage = LeadStage.DISCOVERED if decision.passed else LeadStage.REJECTED_BY_ICP
```

И там, где формируется enrichment для записи (исполнитель находит блок, где собирается payload с `enrichment`), добавить мёрж contact_search_blob в enrichment, не перетирая существующие ключи:

```python
    enrichment_payload = {}
    if contact_search_blob is not None:
        enrichment_payload["contact_search"] = contact_search_blob
```

Если `_upsert_lead` сейчас НЕ пишет enrichment вовсе (только при insert), исполнитель добавляет `enrichment` в values insert-ветки и в on_conflict_do_update через `func.coalesce`/jsonb-мёрж по образцу researcher/runner.py:386 (`func.coalesce(Lead.email, stmt.excluded.email)`). Для JSONB-мёржа: `Lead.enrichment.op("||")(stmt.excluded.enrichment)` сохраняет старые ключи и добавляет новые.

- [ ] **Step 5: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py -v`
Expected: PASS (3 теста)

- [ ] **Step 6: Запустить regression — старые Hunter-тесты не сломаны**

Run: `.venv/bin/pytest tests/test_hunter_upsert_safety.py tests/test_hunter_already_contacted.py -v`
Expected: PASS (защита воронки и already_contacted работают как раньше)

- [ ] **Step 7: Коммит**

```bash
git add backend/agents/hunter/runner.py tests/test_hunter_contact_enrichment.py
git commit -m "feat(sprint14): _upsert_lead - target_stage + merge contact_search v enrichment"
```

---

## Task 8: Hunter runner — врезка contact_finder в _process_one

**Files:**
- Modify: `backend/agents/hunter/runner.py:557-569` (ветка decision.passed)
- Test: `tests/test_hunter_contact_enrichment.py` (дополняем integration)

- [ ] **Step 1: Написать падающий integration-тест**

Добавить в `tests/test_hunter_contact_enrichment.py`:

```python
import pytest
from unittest.mock import AsyncMock, patch
from backend.agents.hunter.contact_finder import ContactSearchResult
from backend.agents.hunter.email_classifier import EmailClass


@pytest.mark.asyncio
async def test_process_one_drops_lead_without_email():
    """Лид без email НЕ сохраняется, инкрементит no_email_skipped."""
    cr = ContactSearchResult(inn="6600000099", chosen_email=None, skip_reason="no_website")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp") as mock_icp, \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "6600000099", "name": "ООО Тест", "okved": "31.0"}):
        mock_icp.return_value = type("D", (), {"passed": True, "reasons": []})()
        await runner._process_one({"data": {"inn": "6600000099"}},
                                  client=AsyncMock(), thresholds=None, stats=stats,
                                  enrich=False)
    # upsert НЕ вызван для дропнутого лида
    mock_upsert.assert_not_called()
    assert stats.no_email_skipped == 1
    assert stats.no_email_reasons.get("no_website") == 1


@pytest.mark.asyncio
async def test_process_one_low_quality_goes_to_quarantine():
    cr = ContactSearchResult(inn="6600000098", chosen_email="info@x.ru",
                             chosen_class=EmailClass.ROLE_COLD, is_low_quality=True,
                             email_source="2gis", website="https://x.ru")
    stats = runner.HunterStats()
    with patch("backend.agents.hunter.runner.contact_finder.find_contacts",
               new=AsyncMock(return_value=cr)), \
         patch("backend.agents.hunter.runner._upsert_lead") as mock_upsert, \
         patch("backend.agents.hunter.runner.passes_icp") as mock_icp, \
         patch("backend.agents.hunter.runner._extract_lead_from_dadata",
               return_value={"inn": "6600000098", "name": "ООО Икс", "okved": "31.0"}):
        mock_icp.return_value = type("D", (), {"passed": True, "reasons": []})()
        await runner._process_one({"data": {"inn": "6600000098"}},
                                  client=AsyncMock(), thresholds=None, stats=stats,
                                  enrich=False)
    # upsert вызван с target_stage=LOW_CONTACT_QUALITY
    _, kwargs = mock_upsert.call_args
    from backend.db.models import LeadStage
    assert kwargs.get("target_stage") == LeadStage.LOW_CONTACT_QUALITY
    assert stats.low_contact_quality == 1
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py::test_process_one_drops_lead_without_email -v`
Expected: FAIL (contact_finder ещё не вызывается в _process_one)

- [ ] **Step 3: Добавить import + врезку в _process_one**

В начало `backend/agents/hunter/runner.py` (рядом с другими import агентов) добавить:

```python
from backend.agents.hunter import contact_finder
```

Затем заменить блок строк 557–569 (ветка после `if not decision.passed: ... return`) на:

```python
    # Поиск контактов: DaData → 2ГИС → hh.ru → Perplexity → http_probe
    contact_result = await contact_finder.find_contacts(
        inn=lead["inn"],
        name=lead.get("name") or "",
        okved=lead.get("okved"),
        region_kladr=lead.get("region_kladr"),
        website_from_dadata=lead.get("website"),
        emails_from_dadata=lead.get("emails_raw") or [],
    )
    stats.contact_search_total_ms += contact_result.elapsed_ms
    if "perplexity" in contact_result.sources_tried:
        stats.perplexity_calls += 1

    if contact_result.chosen_email is None:
        stats.no_email_skipped += 1
        stats.add_no_email_reason(contact_result.skip_reason or "unknown")
        logger.info("Hunter: лид {} без email ({}), DROP",
                    lead["inn"], contact_result.skip_reason)
        if on_progress is not None:
            try:
                on_progress(stats)
            except Exception:
                logger.exception("Hunter: on_progress callback failed, продолжаю")
        return

    # Email найден — обогащаем lead и определяем стадию
    if contact_result.website:
        lead["website"] = contact_result.website
    lead["email"] = contact_result.chosen_email
    if contact_result.chosen_phone:
        lead["phone"] = contact_result.chosen_phone
    if contact_result.email_source:
        stats.add_email_source(contact_result.email_source)

    target_stage = (
        LeadStage.LOW_CONTACT_QUALITY
        if contact_result.is_low_quality
        else LeadStage.DISCOVERED
    )
    if contact_result.is_low_quality:
        stats.low_contact_quality += 1

    features = _build_features(lead)
    score_result = compute_score(features)
    logger.debug(
        "Hunter accept: {} {} score={}/{} stage={} email={} ({})",
        lead["inn"], lead.get("name"), score_result.score, score_result.max_possible,
        target_stage.value, contact_result.chosen_email, contact_result.email_source,
    )
    stats.accepted += 1
    _upsert_lead(
        lead, decision, features=features, job_id=job_id,
        target_stage=target_stage,
        contact_search_blob=contact_result.to_enrichment_dict(),
    )
    if on_progress is not None:
        try:
            on_progress(stats)
        except Exception:
            logger.exception("Hunter: on_progress callback failed, продолжаю")
```

Примечание: убедиться, что `lead` dict содержит ключ `website` — в `_extract_lead_from_dadata` его может не быть (DaData на free-тарифе не отдаёт). `lead.get("website")` вернёт None — это ок.

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_hunter_contact_enrichment.py -v`
Expected: PASS (все тесты, включая 2 новых integration)

- [ ] **Step 5: Запустить полный regression Hunter**

Run: `.venv/bin/pytest tests/ -k hunter -v`
Expected: PASS (все hunter-тесты)

- [ ] **Step 6: Коммит**

```bash
git add backend/agents/hunter/runner.py tests/test_hunter_contact_enrichment.py
git commit -m "feat(sprint14): vrezka contact_finder v Hunter - DROP bez email, karantin dlya info@"
```

---

## Task 9: Manual-test источников (2ГИС + Perplexity) на реальных ИНН

**Files:** нет (ручная проверка через CLI)

- [ ] **Step 1: Обновить публичный ключ 2ГИС**

Открыть https://2gis.ru в браузере, в DevTools → Network найти запрос к `catalog.api.2gis.com`, скопировать параметр `key`. Заменить `DEFAULT_PUBLIC_KEY` в `backend/sources/two_gis.py` либо положить в `.env` как `TWO_GIS_KEY=...`.

- [ ] **Step 2: Прогнать 2ГИС на 3 реальных свердловских ИНН**

Взять 3 ИНН из существующих лидов: `.venv/bin/python -c "from backend.db.session import SessionLocal; from backend.db.models import Lead; s=SessionLocal(); [print(l.inn, l.name) for l in s.query(Lead).limit(3)]"`

Затем (создать одноразовый CLI-вызов или python -c):
```bash
.venv/bin/python -c "import asyncio; from backend.sources.two_gis import lookup; print(asyncio.run(lookup('<INN>', '<NAME>', '6600000000000')))"
```
Expected: либо `inn_verified=True` с контактами, либо `found=False`/`2gis_blocked`. Зафиксировать в заметках, что реально приходит.

- [ ] **Step 3: Прогнать Perplexity на тех же 3 ИНН (стоит деньги — при пользователе)**

Run: `.venv/bin/python -m backend.sources.llm_contact_search <INN1> <INN2> <INN3>`
Expected: для каждого ИНН печатается found/confidence/email/verified_via. Проверить, что verified_via-валидация отрабатывает (нет выдуманных контактов).

- [ ] **Step 4: Зафиксировать наблюдения**

Записать в заметки сессии: сколько из 3 дали валидный email через 2ГИС, сколько через Perplexity, были ли блокировки. Это вход для решения о темпе прогона. (Коммит не требуется — это ручная проверка.)

---

## Task 10: API endpoint — promote из карантина

**Files:**
- Modify: найти роутер лидов (`grep -rn "APIRouter\|/leads" backend/api/` — вероятно `backend/api/leads.py`)
- Test: `tests/test_promote_endpoint.py`

- [ ] **Step 1: Найти существующий роутер лидов и паттерн endpoint'ов**

Run: `grep -rn "router\|@.*\.\(get\|post\)\|/leads" backend/api/*.py | head -30`
Expected: видим файл и стиль (response_model, Depends(get_db) и т.п.).

- [ ] **Step 2: Написать падающий тест**

```python
# tests/test_promote_endpoint.py
import pytest
from fastapi.testclient import TestClient
from backend.main import app   # исполнитель уточняет путь к FastAPI app
from backend.db.models import LeadStage

client = TestClient(app)


def test_promote_requires_valid_source_stage(monkeypatch):
    # Лид в DISCOVERED нельзя promote (только из LOW_CONTACT_QUALITY)
    # Исполнитель мокает БД-слой под существующий паттерн проекта.
    resp = client.post("/api/leads/0000000000/promote",
                       json={"to_stage": "discovered"})
    assert resp.status_code in (400, 404, 409)
```

Примечание исполнителю: тест-обвязка БД зависит от того, как в проекте устроены фикстуры (см. `tests/conftest.py`). Привести в соответствие с тем, как тестируется `tests/test_hunter_api.py`.

- [ ] **Step 3: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_promote_endpoint.py -v`
Expected: FAIL (endpoint 404 — не существует)

- [ ] **Step 4: Реализовать endpoint**

В роутере лидов добавить (адаптировать под стиль проекта — Pydantic-модель запроса, сессия через Depends):

```python
from pydantic import BaseModel

class PromoteRequest(BaseModel):
    to_stage: str                  # "discovered" | "rejected_by_icp"
    chosen_email: str | None = None

@router.post("/leads/{inn}/promote")
def promote_lead(inn: str, body: PromoteRequest, session=Depends(get_session)):
    lead = session.get(Lead, inn)
    if lead is None:
        raise HTTPException(404, "lead not found")
    if lead.stage != LeadStage.LOW_CONTACT_QUALITY:
        raise HTTPException(409, "lead is not in low_contact_quality")
    target = {"discovered": LeadStage.DISCOVERED,
              "rejected_by_icp": LeadStage.REJECTED_BY_ICP}.get(body.to_stage)
    if target is None:
        raise HTTPException(400, "invalid to_stage")
    if body.chosen_email:
        classified = ((lead.enrichment or {}).get("contact_search") or {}).get("email_classified") or {}
        all_known = {e for lst in classified.values() for e in lst}
        if body.chosen_email not in all_known:
            raise HTTPException(400, "chosen_email not among found candidates")
        lead.email = body.chosen_email
    lead.stage = target
    session.commit()
    logger.info("promote: {} → {} (email={})", inn, target.value, lead.email)
    return {"inn": inn, "stage": target.value, "email": lead.email}
```

- [ ] **Step 5: Запустить — убедиться, что проходит**

Run: `.venv/bin/pytest tests/test_promote_endpoint.py -v`
Expected: PASS

- [ ] **Step 6: Коммит**

```bash
git add backend/api/ tests/test_promote_endpoint.py
git commit -m "feat(sprint14): POST /leads/{inn}/promote - vyvod iz karantina"
```

---

## Task 11: Streamlit UI — карантин в Inbox + Hunter-таб метрики

**Files:**
- Modify: Streamlit Inbox-таб и Hunter-таб (исполнитель находит через `grep -rln "st\." streamlit_app/ frontend/ 2>/dev/null` или аналог; в Sprint 13 добавлялись Hunter-таб и Inbox-фильтр)

- [ ] **Step 1: Найти Streamlit-файлы Inbox и Hunter**

Run: `grep -rln "Hunter\|Inbox\|stage\|source_run_id" --include=*.py | grep -i streamlit`
Expected: файлы UI из Sprint 13.

- [ ] **Step 2: Inbox — добавить фильтр-чип карантина**

В список стадий фильтра Inbox добавить опцию `low_contact_quality` с подписью `Low Contact ⚠️`. Запрос к API/БД фильтрует по этой стадии (по образцу существующего фильтра стадий).

- [ ] **Step 3: Inbox — карточка карантинного лида**

На карточке лида в стадии `low_contact_quality` показать:
- бейдж `⚠️ Низкое качество контакта`
- подпись из `enrichment.contact_search`: `chosen_email_class · email_source · is_public_provider`
- развёрнутый список всех email из `email_classified`
- кнопки: «Подтвердить → DISCOVERED» (вызов `POST /leads/{inn}/promote` с `to_stage=discovered`), «Сменить email» (select из кандидатов + promote с chosen_email), «Отбросить» (promote с `to_stage=rejected_by_icp`)

- [ ] **Step 4: Hunter-таб — показать новые метрики**

В блок результата job добавить из HunterStats: `no_email_skipped` с разбивкой `no_email_reasons`, `low_contact_quality` (со ссылкой на Inbox-фильтр), топ `email_sources`, `perplexity_calls`.

- [ ] **Step 5: Ручная проверка UI**

Запустить Streamlit (исполнитель использует команду запуска из памяти `project_local_env.md` / `project_sprint75_done_20260519.md`), прогнать Hunter на тестовой выборке, проверить: метрики видны, карантинный фильтр работает, кнопка «Подтвердить» переводит лид в DISCOVERED и он исчезает из карантина.

- [ ] **Step 6: Коммит**

```bash
git add <streamlit files>
git commit -m "feat(sprint14): Streamlit - karantin v Inbox + metriki poiska email v Hunter-tabe"
```

---

## Task 12: Финальная проверка и сводка

- [ ] **Step 1: Полный прогон тестов**

Run: `.venv/bin/pytest tests/ -v`
Expected: все зелёные, новых регрессий нет.

- [ ] **Step 2: Проверка критериев готовности из spec**

Пройтись по разделу «Критерии готовности» spec'а:
1. enum содержит low_contact_quality ✓
2. Hunter не сохраняет без email, info@ → карантин, живые → DISCOVERED ✓ (test_hunter_contact_enrichment)
3. UI показывает карантин ✓ (Task 11 manual)
4. promote работает ✓ (Task 10)
5. тесты зелёные ✓
6. manual CLI 2ГИС/Perplexity отработали ✓ (Task 9)

- [ ] **Step 3: Обновить память сессии**

Сохранить в auto-memory: что Sprint 14 закрыт, какие реальные результаты дали 2ГИС/Perplexity на manual-тесте (доля валидных email), что осталось в backlog (socials в outreach → Sprint 15, ПермТПП email-scoring → Sprint 15).
```
