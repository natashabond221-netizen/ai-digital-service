# Auto-Assistant Niche («Авто-Помощник») Implementation Plan

> **СТАТУС: РЕАЛИЗОВАНО 2026-06-11** на ветке `feat/auto-assistant-niche` (от main).
> Все 9 задач + новая Task 6.5 закрыты, 343 passed / 2 pre-existing reengage-red.
> Финальное code-review: APPROVED, 0 critical/important. См. «Итоги реализации» внизу.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ввести седьмой пакет «Авто-Помощник» — горизонтальную нишу под общую боль любого SMB — и сделать его новым универсальным fallback в niche_router вместо Авто-Сервиса.

**Architecture:** Детерминированный routing ОКВЭД→пакет в `niche_router._classify` меняет fallback на Авто-Помощник; Авто-Сервис получает явные keyword-правила (word-boundary для «СТО»/«автосервис», чтобы не стать недостижимым); холдинги 70.22 переезжают на Авто-Помощник. Контент pitch (5 словарей) и ветка скоринга briefer добавляются по существующему паттерну 6 ниш. SoW-схема и pricing синхронизируются.

**Tech Stack:** Python 3.12, dataclasses, pytest, loguru, YAML (pricing), Pydantic Literal (sow schema).

**Точные пути файлов (проверено по коду 2026-06-11):**
- `backend/services/niche_router.py`
- `backend/agents/pain_mapper/prompts.py`
- `backend/agents/pain_mapper/runner.py` (только `PAIN_MAPPER_VERSION`, строка 85)
- `backend/agents/briefer/runner.py`
- `backend/agents/sow_architect/schema.py`
- `backend/config/pricing.yaml`
- `tests/test_niche_router.py`, новый `tests/test_assistant_niche.py`

**Терминология:** везде «помощник», НЕ «ассистент». URL-type / niche_type = `assistant`.

**ВЕТКА (сделать ДО Task 1):** работать в отдельной ветке `feat/auto-assistant-niche`, отведённой от `main` — НЕ в `fix/accountant-whitelist-and-73-11-routing` (там PR #3, другая фича). Спек и план уже закоммичены в ту ветку; для реализации создать новую от main:
```bash
git checkout main && git checkout -b feat/auto-assistant-niche
```
Затем перед Task 1 зафиксировать baseline (см. Task 9 KNOWN BASELINE).

**ВАЖНО про скоринг qa2:** `qa2_main_routine` — свободный текст. Его НЕ скорим числовыми весами. Он идёт только в `raw_answers` (и опционально в reasoning через `_build_result`). Числовой score считаем по корзинам qa1 (часы) и qa4 (команда). Это решение из спека §8.

**Известный соседний техдолг (НЕ наша фича, но задевает Task 7):** `sow_architect/schema.py:37` отстал — `PackageName` содержит только 4 пакета (нет Авто-Селлер, Авто-Бухгалтер). Чтобы новый пакет валидировался И не оставлять схему сломанной, Task 7 добавляет ВСЕ недостающие пакеты сразу.

---

## File Structure

| Файл | Ответственность | Изменение |
|---|---|---|
| `niche_router.py` | Детерминированный routing | `Авто-Помощник` в `VALID_PACKAGES`; fallback → Авто-Помощник; word-boundary keyword'ы Авто-Сервиса; holding 70.22 → Авто-Помощник; обновить docstring `_classify` |
| `prompts.py` | Контент pitch по нишам | +5 записей `assistant`/`Авто-Помощник` в словари; чистка WhatsApp в Авто-Бухгалтере (строка 127) |
| `pain_mapper/runner.py` | Версия промпта | bump `PAIN_MAPPER_VERSION` v10.3 → v10.4 |
| `briefer/runner.py` | Скоринг анкеты | `NICHE_ASSISTANT`, `PKG_ASSISTANT`, в `VALID_NICHE_TYPES`; ветка `_calculate_score_assistant`; явный `if` в диспатче |
| `sow_architect/schema.py` | Валидация SoW | `PackageName` Literal: добавить Авто-Селлер, Авто-Бухгалтер, Авто-Помощник |
| `pricing.yaml` | Прайсинг | блок `Авто-Помощник` (двухступенчатый) |
| `tests/test_niche_router.py` | Регресс роутера | переписать fallback-тест; holding→Помощник; word-boundary |
| `tests/test_assistant_niche.py` | Новая ниша | VALID_NICHE_TYPES, диспатч, скоринг, PACKAGE_TO_TYPE |
| `tests/test_pain_mapper_v103_branch.py` | Версия | обновить ассерт v10.3 → v10.4 |

---

## Task 1: niche_router — `Авто-Помощник` в VALID_PACKAGES и fallback

**Files:**
- Modify: `backend/services/niche_router.py` (`VALID_PACKAGES` ~21-28; fallback в `_classify` ~178-183)
- Test: `tests/test_niche_router.py`

- [ ] **Step 1: Write the failing test** — переписать существующий тест fallback. Сначала найди текущий тест: `grep -n "fallback\|Авто-Сервис" tests/test_niche_router.py`. Замени тело теста (имя оставь `test_fallback_*` если оно так называется, иначе используй имя ниже) на:

```python
def test_fallback_goes_to_assistant():
    """Непокрытый ОКВЭД без keyword → Авто-Помощник (новый универсальный fallback)."""
    from backend.services.niche_router import _classify
    result = _classify("64.19", "ООО Эквайринг-Партнёр")  # фин-услуги, непрофиль
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "fallback"


def test_assistant_in_valid_packages():
    from backend.services.niche_router import VALID_PACKAGES
    assert "Авто-Помощник" in VALID_PACKAGES
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service && python -m pytest tests/test_niche_router.py::test_fallback_goes_to_assistant tests/test_niche_router.py::test_assistant_in_valid_packages -v`
Expected: FAIL — `assert 'Авто-Сервис' == 'Авто-Помощник'` и/или `'Авто-Помощник' not in VALID_PACKAGES`.

- [ ] **Step 3: Implement** — в `niche_router.py`:

(а) Добавить пакет в `VALID_PACKAGES` (после `"Авто-Селлер",`):
```python
VALID_PACKAGES = (
    "Авто-Сейлз",
    "Авто-Юрист",
    "Авто-Сервис",
    "Авто-Пилорама",
    "Авто-Бухгалтер",
    "Авто-Селлер",
    "Авто-Помощник",
)
```

(б) Заменить fallback-блок в конце `_classify` (был `return NicheClassification("Авто-Сервис", "fallback")` + два warning со словами `→ Авто-Сервис`):
```python
    # --- Step 4: FALLBACK → Авто-Помощник (горизонтальная ниша, релевантна всем) ---
    if not okved_norm:
        logger.warning("niche_router: пустой ОКВЭД, name={!r} → Авто-Помощник", name)
    else:
        logger.warning(
            "niche_router: ОКВЭД {!r} не покрыт правилами, name={!r} → Авто-Помощник",
            okved,
            name,
        )
    return NicheClassification("Авто-Помощник", "fallback")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_niche_router.py::test_fallback_goes_to_assistant tests/test_niche_router.py::test_assistant_in_valid_packages -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/services/niche_router.py tests/test_niche_router.py
git commit -m "feat(niche): Авто-Помощник в VALID_PACKAGES + новый fallback"
```

---

## Task 2: niche_router — word-boundary keyword'ы для Авто-Сервиса

**Зачем:** После смены fallback Авто-Сервис перестаёт быть достижим через fallback. Даём ему явные keyword-правила. «СТО» нельзя матчить подстрокой (ловит «сто**лярная**», «ча**сто**та») — нужен word-boundary regex. Существующие подстрочные keyword'ы (опт, юрист и т.д.) НЕ трогаем — отдельный механизм только для word-boundary.

**Files:**
- Modify: `backend/services/niche_router.py` (импорт `re`; новый кортеж `_NAME_KEYWORDS_WORD_BOUNDARY`; вставка проверки в `_classify` Step 3 ПЕРЕД подстрочным циклом)
- Test: `tests/test_niche_router.py`

- [ ] **Step 1: Write the failing test**

```python
import pytest
from backend.services.niche_router import _classify


@pytest.mark.parametrize("name", [
    "ООО Автосервис на Мира",
    "СТО Восток",
    "ИП Иванов, автосервис",
    "Мастерская Гаражкина",
    "Авторемонт Профи",
    "Центр ремонт авто",
])
def test_service_keywords_match(name):
    """Явные авто-сигналы → Авто-Сервис (иначе ушли бы в fallback Помощник)."""
    result = _classify("00.00", name)  # ОКВЭД не покрыт → решает keyword
    assert result.package == "Авто-Сервис"
    assert result.routing_path == "keyword"


@pytest.mark.parametrize("name", [
    "ООО Столярный цех",          # «сто» как подстрока в «столярный» — НЕ Авто-Сервис
    "Частота-Телеком",            # «сто» внутри «частота» — НЕ должно матчить
    "Ремонт квартир под ключ",    # голый «ремонт» — НЕ автосервис
    "Ремонт телефонов Pro",       # голый «ремонт» — НЕ автосервис
])
def test_service_false_positives_go_to_assistant(name):
    """«сто» как подстрока и голый «ремонт» НЕ должны ловиться как Авто-Сервис.

    Чистый ассерт без исключений: ни один из этих кейсов не содержит
    легитимного авто-слова (мастерская/сервис/автосервис), поэтому все
    обязаны уйти в fallback Авто-Помощник.
    """
    result = _classify("00.00", name)
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "fallback"
```

> Примечание для исполнителя: все 4 кейса — однозначные false-positives (ни одного легитимного авто-слова), поэтому ассерт строгий: `package == "Авто-Помощник"` и `routing_path == "fallback"`. Если захочешь добавить позитивный кейс с «мастерская» — он идёт в `test_service_keywords_match` (ожидает Авто-Сервис), НЕ сюда.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_niche_router.py::test_service_keywords_match -v`
Expected: FAIL — все уходят в `fallback`/`Авто-Помощник`, т.к. keyword-правил Авто-Сервиса ещё нет.

- [ ] **Step 3: Implement** — в `niche_router.py`:

(а) В импорты вверху добавить `import re` (после `from __future__ import annotations`, рядом с stdlib):
```python
import re
```

(б) Рядом с `_NAME_KEYWORDS` добавить новый кортеж word-boundary keyword'ов. Подстрочные keyword'ы (мастерская, сервис) могут жить в обычном `_NAME_KEYWORDS`, но для единообразия Авто-Сервиса держим всё в одном word-boundary кортеже — это безопаснее (сервис как подстрока ловит «сервис**ный центр бытовой**»). Кладём паттерны как готовые regex:
```python
# Word-boundary keyword'ы Авто-Сервиса. Подстрока тут опасна:
# «СТО» ловит «столярная»/«частота», «сервис» — «сервисный центр бытовой
# техники». Матчим по границам слова через \b. Каждый элемент —
# (regex_pattern, package). Срабатывает ПЕРЕД подстрочным _NAME_KEYWORDS.
# Голый «ремонт» сознательно НЕ берём (ремонт квартир/техники — не авто).
_NAME_KEYWORDS_WORD_BOUNDARY: tuple[tuple[str, str], ...] = (
    (r"\bавтосервис\w*", "Авто-Сервис"),
    (r"\bсто\b", "Авто-Сервис"),
    (r"\bмастерск\w*", "Авто-Сервис"),
    (r"\bсервис\w*", "Авто-Сервис"),
    (r"\bавторемонт\w*", "Авто-Сервис"),
    (r"\bремонт\s+авто\w*", "Авто-Сервис"),
)
```

(в) В `_classify`, в начале Step 3 (внутри `if name_cf:`), ПЕРЕД циклом по `_NAME_KEYWORDS`:
```python
    # --- Step 3: KEYWORD (только если 1 и 2 не сработали) ---
    if name_cf:
        # 3a. Word-boundary keyword'ы (Авто-Сервис) — приоритет над подстрокой.
        for pattern, package in _NAME_KEYWORDS_WORD_BOUNDARY:
            if re.search(pattern, name_cf):
                return NicheClassification(package, "keyword", keyword_matched=pattern)
        # 3b. Подстрочные keyword'ы (опт, юрист, бухгалтер и т.д.).
        for keyword, package in _NAME_KEYWORDS:
            if keyword in name_cf:
                return NicheClassification(package, "keyword", keyword_matched=keyword)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_niche_router.py::test_service_keywords_match tests/test_niche_router.py::test_service_false_positives_go_to_assistant -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/services/niche_router.py tests/test_niche_router.py
git commit -m "feat(niche): word-boundary keyword-правила для Авто-Сервиса"
```

---

## Task 3: niche_router — холдинги 70.22 → Авто-Помощник

**Files:**
- Modify: `backend/services/niche_router.py` (блок `exact_70_22_holding` ~135-138; docstring `_classify`)
- Test: `tests/test_niche_router.py`

- [ ] **Step 1: Write the failing test**

```python
from backend.services.niche_router import _classify


def test_holding_70_22_goes_to_assistant():
    """УК/холдинг (70.22 + стоп-слово) → Авто-Помощник (рутина у главного)."""
    result = _classify("70.22", "ООО УК Прикамье-Холдинг")
    assert result.package == "Авто-Помощник"
    assert result.routing_path == "exact_70_22_holding"


def test_70_22_without_stopword_still_legal():
    """70.22 без холдинг-стоп-слова → по-прежнему Авто-Юрист (регресс)."""
    result = _classify("70.22", "ООО Консалт-Групп Право")
    # «групп» — стоп-слово, уйдёт в holding. Берём имя без стоп-слов:
    result = _classify("70.22", "ООО Бизнес-Консультант")
    assert result.package == "Авто-Юрист"
    assert result.routing_path == "exact_70_22_legal"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_niche_router.py::test_holding_70_22_goes_to_assistant -v`
Expected: FAIL — `assert 'Авто-Сервис' == 'Авто-Помощник'`.

- [ ] **Step 3: Implement** — в `_classify` заменить только holding-ветку:

```python
    prefix_5 = okved_norm[:_OKVED_PREFIX_LEN]
    if prefix_5 == "70.22":
        if any(sw in name_cf for sw in _HOLDING_STOPWORDS):
            # УК/инвест/холдинг = рутина у главного → Авто-Помощник (был Авто-Сервис).
            return NicheClassification("Авто-Помощник", "exact_70_22_holding")
        return NicheClassification("Авто-Юрист", "exact_70_22_legal")
```

Также обновить docstring `_classify`: в строке шага 4 заменить `FALLBACK → Авто-Сервис` на `FALLBACK → Авто-Помощник` (косметика, чтобы doc не врал).

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_niche_router.py -v`
Expected: PASS (весь файл — проверяем что не сломали остальные ветки).

- [ ] **Step 5: Commit**

```bash
git add backend/services/niche_router.py tests/test_niche_router.py
git commit -m "fix(niche): холдинги 70.22 → Авто-Помощник (рутина у главного)"
```

---

## Task 4: prompts.py — 5 записей контента для assistant + чистка WhatsApp

**Files:**
- Modify: `backend/agents/pain_mapper/prompts.py` (`NICHE_INTRO` ~32-39; `PACKAGE_TO_TYPE` ~45-52; `NICHE_QUESTIONS` ~60-96; `NICHE_PAIN_HINT` ~99-134 + строка 127; `NICHE_PRODUCT_DESC` ~137-169)
- Test: `tests/test_assistant_niche.py` (новый)

- [ ] **Step 1: Write the failing test** — создать `tests/test_assistant_niche.py`:

```python
"""Тесты ниши «Авто-Помощник» (горизонтальный fallback, тип assistant)."""
from backend.agents.pain_mapper import prompts


def test_package_to_type_assistant():
    assert prompts.PACKAGE_TO_TYPE["Авто-Помощник"] == "assistant"


def test_niche_intro_has_assistant():
    assert "Авто-Помощник" in prompts.NICHE_INTRO
    assert "помощник" in prompts.NICHE_INTRO["Авто-Помощник"].lower()


def test_niche_questions_assistant_has_five():
    qs = prompts.NICHE_QUESTIONS["assistant"]
    assert len(qs) == 5
    keys = [k for k, _ in qs]
    assert keys == [
        "qa1_routine_hours",
        "qa2_main_routine",
        "qa3_channels",
        "qa4_team_size",
        "qa5_tools",
    ]


def test_pain_hint_and_desc_present():
    assert "Авто-Помощник" in prompts.NICHE_PAIN_HINT
    assert "Авто-Помощник" in prompts.NICHE_PRODUCT_DESC


def test_no_whatsapp_in_accountant_pain_hint():
    """WhatsApp вычищен из Авто-Бухгалтера (Meta запрещена в РФ)."""
    assert "whatsapp" not in prompts.NICHE_PAIN_HINT["Авто-Бухгалтер"].lower()


def test_no_whatsapp_in_assistant_content():
    for text in (
        prompts.NICHE_PAIN_HINT["Авто-Помощник"],
        prompts.NICHE_PRODUCT_DESC["Авто-Помощник"],
        prompts.NICHE_INTRO["Авто-Помощник"],
    ):
        assert "whatsapp" not in text.lower()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_assistant_niche.py -v`
Expected: FAIL — `KeyError: 'Авто-Помощник'` / `'assistant'`.

- [ ] **Step 3: Implement** — в `prompts.py` добавить записи (терминология: «помощник», НЕ «ассистент»):

(а) `NICHE_INTRO` — добавить после `"Авто-Селлер": ...,`:
```python
    "Авто-Помощник": "я помогаю собственникам малого бизнеса снимать с себя рутину — переписки, напоминания, типовые задачи",
```

(б) `PACKAGE_TO_TYPE` — добавить:
```python
    "Авто-Помощник": "assistant",
```

(в) `NICHE_QUESTIONS` — добавить новый ключ `"assistant"` (формат: список кортежей `(key, question)`):
```python
    "assistant": [  # Авто-Помощник — горизонтальный fallback, рутина у собственника
        ("qa1_routine_hours", "Сколько часов в день у вас лично уходит на рутину? (до 1 часа / 1–3 часа / 4–5 часов / 5+ часов)"),
        ("qa2_main_routine", "Какая рутинная задача бесит больше всего? (своими словами)"),
        ("qa3_channels", "Через сколько каналов общаетесь с клиентами? (мессенджеры / почта / звонки / Telegram)"),
        ("qa4_team_size", "Сколько человек в команде, не считая вас?"),
        ("qa5_tools", "Какие инструменты используете сейчас? (Excel / CRM / блокнот / ничего)"),
    ],
```

(г) `NICHE_PAIN_HINT` — добавить запись Авто-Помощника:
```python
    "Авто-Помощник": (
        "у собственника малого бизнеса день расходится на мелочи: ответить "
        "в мессенджерах, не упустить заявку, напомнить себе и команде про "
        "задачи, собрать в кучу то, что разбросано по чатам и таблицам — "
        "и к вечеру до главного руки так и не дошли"
    ),
```

(д) `NICHE_PRODUCT_DESC` — добавить запись:
```python
    "Авто-Помощник": (
        "мы начинаем с одного Telegram-бота, который закрывает вашу самую "
        "болезненную рутину — а дальше, если зайдёт, наращиваем помощника "
        "под остальные задачи"
    ),
```

(е) Чистка WhatsApp в `NICHE_PAIN_HINT["Авто-Бухгалтер"]` (строка ~127). Заменить:
```python
        "уходит на напоминания в WhatsApp каждому клиенту в отдельности, "
```
на:
```python
        "уходит на напоминания в мессенджерах каждому клиенту в отдельности, "
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_assistant_niche.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/pain_mapper/prompts.py tests/test_assistant_niche.py
git commit -m "feat(assistant): контент Авто-Помощника (5 словарей) + чистка WhatsApp"
```

---

## Task 5: pain_mapper — bump PAIN_MAPPER_VERSION v10.3 → v10.4

**Зачем:** Правило проекта — меняешь промпт → поднимаешь версию, иначе `_is_cache_fresh()` (runner.py:383) не инвалидирует старые вердикты и лиды останутся со старым pitch. Мы изменили `prompts.py` (Task 4) → bump обязателен.

**Files:**
- Modify: `backend/agents/pain_mapper/runner.py:85`
- Test: `tests/test_pain_mapper_v103_branch.py`

- [ ] **Step 1: Update the test** — найти ассерт версии: `grep -n "v10.3\|PAIN_MAPPER_VERSION" tests/test_pain_mapper_v103_branch.py`. Заменить `== "v10.3"` на `== "v10.4"`:

```python
def test_pain_mapper_version_bumped_to_v104() -> None:
    """Авто-Помощник: bump промпта инвалидирует кэш pain_verdict."""
    from backend.agents.pain_mapper.runner import PAIN_MAPPER_VERSION
    assert PAIN_MAPPER_VERSION == "v10.4"
```

> Переименование функции теста (`v103` → `v104`) опционально — если переименовываешь, проверь что нет внешних ссылок: `grep -rn "test_pain_mapper_version_bumped" tests/`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_pain_mapper_v103_branch.py -v`
Expected: FAIL — `assert 'v10.3' == 'v10.4'`.

- [ ] **Step 3: Implement** — в `runner.py:85`:
```python
PAIN_MAPPER_VERSION = "v10.4"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_pain_mapper_v103_branch.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/pain_mapper/runner.py tests/test_pain_mapper_v103_branch.py
git commit -m "chore(pain-mapper): bump PAIN_MAPPER_VERSION v10.4 (Авто-Помощник)"
```

---

## Task 6: briefer — ветка скоринга `_calculate_score_assistant` + диспатч

**Files:**
- Modify: `backend/agents/briefer/runner.py` (константы ~58-74; `VALID_NICHE_TYPES` ~64-67; новая функция рядом с `_calculate_score_seller`; диспатч `calculate_score` ~661-686)
- Test: `tests/test_assistant_niche.py`

**Скоринг (решение из спека §8):** score по корзинам qa1 (часы) и qa4 (команда). qa2 — свободный текст, в score НЕ идёт (только в raw_answers). qa1 парсим как корзину: «до 1 часа» / «1–3 часа» / «4–5 часов» / «5+ часов». `_parse_number("5+ часов")` → 5; `_parse_number("до 1 часа")` → 1; `_parse_number("1–3 часа")` → 1 (берёт первое число). Это «грязно» для нижних корзин, поэтому матчим по подстрокам текста корзины, а не только по числу.

- [ ] **Step 1: Write the failing test** — добавить в `tests/test_assistant_niche.py`:

```python
from backend.agents.briefer import runner as briefer


def test_assistant_in_valid_niche_types():
    assert "assistant" in briefer.VALID_NICHE_TYPES


def test_dispatch_routes_assistant():
    """calculate_score с niche_type='assistant' → ветка assistant, пакет Авто-Помощник."""
    answers = {
        "qa1_routine_hours": "5+ часов",
        "qa2_main_routine": "отвечаю в трёх чатах одновременно",
        "qa3_channels": "мессенджеры; почта; звонки",
        "qa4_team_size": "4",
        "qa5_tools": "Excel",
    }
    result = briefer.calculate_score(answers, niche_type="assistant")
    assert result["recommended_package"] == "Авто-Помощник"
    assert result["score"] > 0
    assert result["urgency"] == "high"  # 5ч+ рутины


def test_assistant_low_signal_low_score():
    """Мало рутины + соло → низкий score, не созрел."""
    answers = {
        "qa1_routine_hours": "до 1 часа",
        "qa2_main_routine": "ничего особо",
        "qa3_channels": "почта",
        "qa4_team_size": "0",
        "qa5_tools": "CRM",
    }
    result = briefer.calculate_score(answers, niche_type="assistant")
    assert result["recommended_package"] == "Авто-Помощник"
    assert result["urgency"] == "low"


def test_assistant_free_text_not_scored():
    """qa2 (свободный текст) не влияет на числовой score — только в raw_answers."""
    base = {
        "qa1_routine_hours": "1–3 часа", "qa3_channels": "почта",
        "qa4_team_size": "2", "qa5_tools": "Excel",
    }
    r1 = briefer.calculate_score({**base, "qa2_main_routine": "короткий текст"}, niche_type="assistant")
    r2 = briefer.calculate_score({**base, "qa2_main_routine": "очень длинный текст про боль боль боль рутина"}, niche_type="assistant")
    assert r1["score"] == r2["score"]
    assert "qa2_main_routine" in r1["raw_answers"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_assistant_niche.py -v`
Expected: FAIL — `'assistant' not in VALID_NICHE_TYPES`; диспатч уходит в wholesale → `recommended_package != "Авто-Помощник"`.

- [ ] **Step 3: Implement** — в `briefer/runner.py`:

(а) Добавить niche-константу (после `NICHE_ACCOUNTANT = "accountant"`):
```python
NICHE_ASSISTANT = "assistant"
```

(б) Добавить в `VALID_NICHE_TYPES`:
```python
VALID_NICHE_TYPES = (
    NICHE_MANUFACTURING, NICHE_LEGAL, NICHE_WHOLESALE, NICHE_SERVICES, NICHE_SELLER,
    NICHE_ACCOUNTANT, NICHE_ASSISTANT,
)
```

(в) Добавить PKG-константу (после `PKG_SELLER = "Авто-Селлер"`):
```python
PKG_ASSISTANT = "Авто-Помощник"
```

(г) Новая ветка рядом с `_calculate_score_seller`:
```python
def _calculate_score_assistant(answers: dict[str, Any]) -> dict[str, Any]:
    """Ветка assistant (горизонтальный fallback) — пакет Авто-Помощник.

    Числовой score только по корзинам qa1 (часы рутины) и qa4 (команда).
    qa2 — свободный текст, в score НЕ участвует (идёт в raw_answers).

    Ожидаемые ключи (см. NICHE_QUESTIONS['assistant']):
        qa1_routine_hours  — корзина (до 1 часа / 1–3 часа / 4–5 часов / 5+ часов)
        qa2_main_routine   — str, свободный текст (НЕ скорим)
        qa3_channels       — str/list (мессенджеры / почта / звонки / Telegram)
        qa4_team_size      — int
        qa5_tools          — str (Excel / CRM / блокнот / ничего)
    """
    score = 0
    pains: list[tuple[int, str | None, str]] = []
    urgency = "low"

    hours_raw = str(answers.get("qa1_routine_hours") or "").lower()
    team_size = _parse_number(answers.get("qa4_team_size"))
    tools = str(answers.get("qa5_tools") or "").lower()

    # qa1 — часы рутины в день (корзины). Матчим по тексту корзины:
    # «5» в начале ловит «5+ часов»; «4» ловит «4–5 часов».
    if "5" in hours_raw:
        score += 4
        pains.append((4, PKG_ASSISTANT, "5+ часов в день уходит на рутину — собственник тонет в мелочах"))
        urgency = "high"
    elif "4" in hours_raw:
        score += 3
        pains.append((3, PKG_ASSISTANT, "4–5 часов в день на рутину вместо стратегии"))
        urgency = "high"
    elif "1" in hours_raw and "до 1" not in hours_raw:
        # «1–3 часа»
        score += 2
        pains.append((2, PKG_ASSISTANT, "1–3 часа в день на типовые задачи"))
        urgency = "medium"
    # «до 1 часа» — клиент не созрел, баллов не добавляем.

    # qa4 — есть команда → рутину можно делегировать боту вместо найма.
    if team_size >= 3:
        score += 2
        pains.append((2, PKG_ASSISTANT, "Команда есть, но рутину тащит собственник"))
    elif team_size >= 1:
        score += 1

    # qa5 — нет инструментов (блокнот/ничего) → всё в голове, сильная боль.
    if "блокнот" in tools or "ничего" in tools or tools in {"", "—"}:
        score += 1
        pains.append((1, PKG_ASSISTANT, "Учёт «в блокноте / в голове» — ничего не автоматизировано"))

    return _build_result(
        score=score,
        recommended_package=PKG_ASSISTANT,
        urgency=urgency,
        weighted_pains=pains,
        raw_answers=answers,
        reasoning_extra=[
            f"hours_raw={hours_raw!r}",
            f"team_size={team_size}",
        ],
    )
```

(д) Явная ветка в диспатче `calculate_score` (ПЕРЕД финальным `return _calculate_score_wholesale(answers)`):
```python
    if niche_type == NICHE_SELLER:
        return _calculate_score_seller(answers)
    if niche_type == NICHE_ASSISTANT:
        return _calculate_score_assistant(answers)
    # wholesale (или unknown / None) — старая логика. ...
    return _calculate_score_wholesale(answers)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_assistant_niche.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/briefer/runner.py tests/test_assistant_niche.py
git commit -m "feat(briefer): ветка скоринга _calculate_score_assistant + явный диспатч"
```

---

## Task 7: sow_architect — `Авто-Помощник` в PackageName (+ синхрон отставших пакетов)

**Зачем:** `schema.py:37` отстал — `PackageName` Literal содержит только 4 пакета (нет Авто-Селлер, Авто-Бухгалтер). Если просто добавить Авто-Помощник — SoW для них всё равно падает на валидации. Добавляем все недостающие за раз (комментарий в файле прямо требует синхрон с PKG_* и pricing.yaml).

**Files:**
- Modify: `backend/agents/sow_architect/schema.py:37`
- Test: `tests/test_assistant_niche.py`

- [ ] **Step 1: Write the failing test** — добавить в `tests/test_assistant_niche.py`:

```python
def test_package_name_literal_has_all_seven():
    from backend.agents.sow_architect.schema import PackageName
    import typing
    allowed = set(typing.get_args(PackageName))
    assert allowed == {
        "Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама",
        "Авто-Селлер", "Авто-Бухгалтер", "Авто-Помощник",
    }
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_assistant_niche.py::test_package_name_literal_has_all_seven -v`
Expected: FAIL — множество содержит только 4 пакета.

- [ ] **Step 3: Implement** — в `schema.py:37`:
```python
PackageName = Literal[
    "Авто-Сейлз", "Авто-Юрист", "Авто-Сервис", "Авто-Пилорама",
    "Авто-Селлер", "Авто-Бухгалтер", "Авто-Помощник",
]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_assistant_niche.py::test_package_name_literal_has_all_seven -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/sow_architect/schema.py tests/test_assistant_niche.py
git commit -m "fix(sow): PackageName Literal — все 7 пакетов (синхрон Селлер/Бухгалтер/Помощник)"
```

---

## Task 8: pricing.yaml — пакет «Авто-Помощник» (двухступенчатый прайс)

**Зачен:** Прайсинг тянется SoW-Architect'ом из конфига. Новый пакет должен иметь запись. Двухступенчатый: вход 50 000 ₽ / 2 недели, расширение MVP от 150 000 ₽.

> ОТКРЫТЫЙ ВОПРОС (спек §8): точные формулировки описания/SLA. Ниже — рабочий черновик в формате существующего пакета. Перед коммитом показать Михаилу текст (description), он может поправить голос. Структура полей менять не нужно.

**Files:**
- Modify: `backend/config/pricing.yaml` (добавить блок после `Авто-Селлер`, ~после строки 171)
- Test: `tests/test_assistant_niche.py`

- [ ] **Step 1: Write the failing test** — добавить в `tests/test_assistant_niche.py`:

```python
def test_pricing_has_assistant():
    import yaml
    from pathlib import Path
    cfg = yaml.safe_load(Path("backend/config/pricing.yaml").read_text(encoding="utf-8"))
    # структура pricing.yaml: пакеты под ключом верхнего уровня (см. остальные ниши)
    pkgs = cfg.get("packages", cfg)  # подстроиться под реальную структуру
    assert "Авто-Помощник" in pkgs
    p = pkgs["Авто-Помощник"]
    assert p["base_price"] == 50000   # цена входа (land), расширение — отдельно
    assert "помощник" in (p.get("short_description", "") + p.get("description", "")).lower()
```

> Перед запуском исполнитель проверяет реальную структуру: `grep -n "Авто-Селлер\|^packages\|base_price" backend/config/pricing.yaml | head`. Если пакеты лежат под ключом `packages:` — оставить `cfg["packages"]`; если на верхнем уровне — поправить тест на `cfg["Авто-Помощник"]`. НЕ гадать — посмотреть файл.

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_assistant_niche.py::test_pricing_has_assistant -v`
Expected: FAIL — `'Авто-Помощник' not in ...`.

- [ ] **Step 3: Implement** — добавить блок в `pricing.yaml` (отступ — как у соседних пакетов, скопировать ровно). `base_price` = цена входа (land-ступень); расширение описываем текстом:

```yaml
  # ───────────── Авто-Помощник ─────────────
  Авто-Помощник:
    code: auto_assistant
    base_price: 50000
    duration_weeks: 2
    short_description: >
      Снимаем с собственника одну самую болезненную рутину — Telegram-бот
      за 2 недели. Если зайдёт — наращиваем помощника под остальные задачи.

    description: |
      У собственника малого бизнеса день уходит не на стратегию, а на сотню
      мелочей: ответить в мессенджерах, не упустить заявку, напомнить себе
      и команде про задачи, свести то, что разбросано по чатам и таблицам.

      Пакет «Авто-Помощник» устроен по принципу land-and-expand. Вход
      (50 000 ₽ / 2 недели): один Telegram-бот, который закрывает ОДНУ —
      самую острую — рутинную боль. Конкретная функция обсуждается под вас.

      Расширение (от 150 000 ₽): если первый бот зашёл, наращиваем помощника
      под остальные задачи — состав и сложность определяем вместе по итогам
      входной ступени.

      Что вы получаете на входе: рабочий бот в проде за 2 недели, минус одна
      ежедневная рутина с ваших плеч, понимание — стоит ли расширять.

    sla:
      response_h: 8
      incidents_h: 48
      uptime_pct: 99.0
    payment_schedule:
      - {stage: "Подписание договора",          pct: 50}
      - {stage: "Сдача бота (2 недели)",         pct: 50}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_assistant_niche.py::test_pricing_has_assistant -v`
Expected: PASS

- [ ] **Step 5: Commit** (после показа текста Михаилу)

```bash
git add backend/config/pricing.yaml tests/test_assistant_niche.py
git commit -m "feat(pricing): пакет Авто-Помощник (двухступенчатый land-and-expand)"
```

---

## Task 9: Регресс — весь набор тестов + проверка непокрытых ниш

**Files:**
- Test: всё

- [ ] **Step 1: Прогнать полный регресс роутера и briefer**

Run: `python -m pytest tests/test_niche_router.py tests/test_assistant_niche.py tests/test_seller_niche.py -v`
Expected: PASS — смена fallback не сломала 6 существующих ниш.

- [ ] **Step 2: Прогнать весь pytest-сьют**

Run: `python -m pytest -q`
Expected: PASS (или ровно те же красные, что были до начала работы — зафиксировать baseline в начале сессии командой `python -m pytest -q 2>&1 | tail -5` перед Task 1).

> **KNOWN BASELINE (проверено 2026-06-11):** на старте уже красные (НЕ регресс этой фичи):
> - `tests/test_reengage_run_once.py::test_run_once_dry_run_with_one_candidate`
> - `tests/test_reengage_run_once.py::test_run_once_dry_run_ignores_disabled_flag`
>
> Это предсуществующий баг на `main` (подтверждён через `git stash`). НЕ чинить в рамках этой фичи, НЕ принимать за свой регресс. Любой ДРУГОЙ красный тест = регресс, разбираться.

- [ ] **Step 3: Smoke — реальный routing непрофильных ОКВЭД**

Run:
```bash
python -c "
from backend.services.niche_router import _classify
for okved, name in [('64.19','Эквайринг-Партнёр'),('62.01','ООО Софт-Девелопмент'),('70.22','УК Холдинг')]:
    r = _classify(okved, name)
    print(okved, '->', r.package, '/', r.routing_path)
"
```
Expected: все три → `Авто-Помощник` (первые два fallback, третий exact_70_22_holding).

- [ ] **Step 4: Commit (если были мелкие правки в регрессе)**

```bash
git add -A
git commit -m "test(assistant): регресс — 6 ниш целы после смены fallback"
```

---

## Финальная проверка перед PR

- [ ] Проверить живые 70.22-холдинг-лиды в проде ТОЛЬКО для информации (спек §3.2): routing влияет лишь на новые/неотправленные. Уже отправленные (SENT+) НЕ переписываем. Команда — по образцу прошлых проверок прода (через веб-консоль Timeweb, см. memory о VPS-доступе).
- [ ] Обновить memory: ниша Авто-Помощник в проде; закрыть техдолг whitelist (assistant теперь в VALID_NICHE_TYPES); отметить, что schema.py досинхронизирована.
- [ ] PR на отдельной ветке `feat/auto-assistant-niche` (НЕ в PR #3).

---

## Открытые вопросы (для согласования при исполнении, не блокируют код)

1. **pricing.yaml текст** (Task 8) — показать description Михаилу перед коммитом, голос.
2. **Веса скоринга** (Task 6) — пороги (5ч+→+4, команда≥3→+2) выбраны по аналогии с seller-веткой; откалибровать после первых живых анкет.
3. **Tilda hidden-имена** — зафиксированы в коде как `qa1_routine_hours … qa5_tools`. Михаил создаёт блок `?type=assistant` в Tilda с ровно этими именами полей.

---

## Итоги реализации (2026-06-11)

**11 коммитов на ветке `feat/auto-assistant-niche`** (от main):

```
b4a0209 feat(niche): Авто-Помощник в VALID_PACKAGES + новый fallback
0f0a8a4 feat(niche): word-boundary keyword-правила для Авто-Сервиса
be7e82a refactor(niche): убрать избыточный паттерн автосервис (покрыт авто\w*сервис)
2aa9ee5 fix(niche): холдинги 70.22 → Авто-Помощник
a004e8a feat(assistant): контент Авто-Помощника (5 словарей) + чистка WhatsApp
cca9ecd chore(pain-mapper): bump PAIN_MAPPER_VERSION v10.4
1056590 feat(briefer): ветка скоринга _calculate_score_assistant + явный диспатч
25c418a fix(briefer): корзина 4–5ч не путается с 5+ в скоринге assistant
666fae3 fix(webhooks): whitelist через briefer.VALID_NICHE_TYPES — assistant не обнуляется
bde9a10 fix(sow): PackageName Literal — все 7 пакетов
f8b76f8 feat(pricing): пакет Авто-Помощник (двухступенчатый)
```

### Расхождения реализации со спеком/планом (учесть при синхроне спека)

1. **INTRO-текст изменён.** План давал «я помогаю собственникам малого бизнеса
   снимать с себя рутину — ...», но тест требовал слова «помощник» в INTRO.
   Реализовано: «я помогаю собственникам малого бизнеса **внедрять AI-помощника,
   который берёт на себя рутину** — переписки, напоминания, типовые задачи».
   Лучше по консистентности (паттерн «я помогаю … внедрять …» как у 6 ниш).

2. **qa1-скоринг уточнён** (фикс 25c418a). Наивный `"5" in hours_raw` ловил
   корзину «4–5 часов» в ветку «5+». Исправлено на точный маркер `"5+"`:
   «5+ часов»→+4/high, «4–5 часов»→+3/high, «1–3 часа»→+2/medium, «до 1 часа»→0.

3. **НОВАЯ Task 6.5 (блокер, не было в плане).** План §4 предполагал, что
   webhook-whitelist уже идёт через `VALID_NICHE_TYPES` («фикс 2026-06-11»). Но
   тот фикс — на ветке PR #3, НЕ в main. На ветке от main whitelist был хардкодом
   в двух местах (webhooks.py ~116, ~640) без assistant И без accountant →
   `?type=assistant` обнулялся, фича не доезжала до скоринга. Исправлено:
   оба whitelist'а заменены на проверку через `briefer.VALID_NICHE_TYPES`
   (убран дубль-хардкод = закрыт техдолг whitelist).

4. **Паттерн Авто-Сервиса** в коде — `\bавто\w*сервис\w*` (а не `сервис` из спека
   §3.1). Голый «сервис» перехватывал бы «НАЛОГ-СЕРВИС» (Бухгалтер) и
   «Завод-Сервис» (Пилорама) до их подстрочных правил.

### Merge-зависимость

- `accountant` НЕ существует в `VALID_NICHE_TYPES` на ветке от main (он в PR #3).
  После Task 6.5 whitelist берёт типы из `VALID_NICHE_TYPES` → когда PR #3 и этот
  PR оба сольются в main, accountant подхватится автоматически. До слияния PR #3
  анкета `?type=accountant` обнуляется (поведение НЕ изменено этим PR — на main
  accountant и так не был в хардкод-whitelist).

### Открытый вопрос для Михаила

- **Текст pricing.yaml** (Task 8, блок «Авто-Помощник») — рабочий черновик,
  закоммичен. Если хочешь поправить голос description — отдельная мелкая правка.
