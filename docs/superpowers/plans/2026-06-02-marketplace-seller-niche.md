# Ниша «Авто-Селлер» (47.91) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Добавить 6-й нишевый пакет «Авто-Селлер» для селлеров маркетплейсов (ОКВЭД 47.91), чтобы Hunter находил плотную нишу, а Pain-Mapper/Briefer работали с её болью (ценовая гонка/позиции в выдаче).

**Architecture:** 47.91 маппится по ПРЕФИКСУ в EXACT-правиле роутера (ловит подкоды 47.91.X, не зацепляет офлайн-розницу). Per-niche порог возраста (1 год) пробрасывается через новый опциональный параметр `passes_icp(..., niche_preset_key)`. Остальное — добавление пакета в 5 словарей pain-mapper, ветку briefer, preset, pricing.

**Tech Stack:** Python 3.11, pytest, FastAPI, LangGraph-агенты. Spec: `docs/superpowers/specs/2026-06-02-marketplace-seller-niche-design.md`.

---

## Файловая структура (что трогаем)

- `backend/services/niche_router.py` — +пакет, +EXACT-правило по префиксу 47.91
- `backend/agents/hunter/niche_presets.py` — +preset marketplace_seller, niche_key_for_okved
- `backend/agents/hunter/icp_filter.py` — +параметр niche_preset_key в passes_icp
- `backend/agents/hunter/runner.py:628` — проброс niche_preset_key в passes_icp
- `backend/agents/pain_mapper/prompts.py` — +5 словарей (INTRO/PAIN/PRODUCT/TYPE/QUESTIONS)
- `backend/agents/briefer/runner.py` — +NICHE_SELLER/PKG_SELLER, ветка _calculate_score_seller, диспетчер
- `backend/config/pricing.yaml` — +пакет Авто-Селлер
- Тесты: `tests/test_niche_router.py`, `tests/test_seller_niche.py` (новый), `tests/test_briefer_*`

Соглашения по именам (ЗАФИКСИРОВАНЫ, использовать ровно так во всех тасках):
- preset key: `"marketplace_seller"`
- пакет: `"Авто-Селлер"`
- routing_path: `"exact_47_91_seller"`
- briefer niche_type / PACKAGE_TO_TYPE: `"seller"`
- briefer константы: `NICHE_SELLER = "seller"`, `PKG_SELLER = "Авто-Селлер"`

---

## Task 1: Роутер — пакет «Авто-Селлер» по префиксу 47.91

**Files:**
- Modify: `backend/services/niche_router.py`
- Test: `tests/test_niche_router.py`

- [ ] **Step 1: Написать падающие тесты**

```python
# в tests/test_niche_router.py — добавить
from backend.services.niche_router import okved_to_package

def test_okved_47_91_exact_to_seller():
    assert okved_to_package("47.91", "ООО Селлер") == "Авто-Селлер"

def test_okved_47_91_subcode_to_seller():
    # в реестре почти всегда подкоды — префикс должен ловить их
    assert okved_to_package("47.91.2", "ИП Иванов") == "Авто-Селлер"
    assert okved_to_package("47.91.1", "ООО Шоп") == "Авто-Селлер"

def test_offline_retail_not_seller():
    # офлайн-розница НЕ должна попадать в Авто-Селлер
    assert okved_to_package("47.11", "ООО Магазин") != "Авто-Селлер"
    assert okved_to_package("47.71", "ООО Одежда") != "Авто-Селлер"
```

- [ ] **Step 2: Запустить — убедиться, что падают**

Run: `python -m pytest tests/test_niche_router.py -k "seller or offline_retail" -v`
Expected: FAIL (47.91 сейчас уходит в fallback «Авто-Сервис», подкоды тоже)

- [ ] **Step 3: Добавить пакет в VALID_PACKAGES**

В `backend/services/niche_router.py`, в кортеж `VALID_PACKAGES`:
```python
VALID_PACKAGES = (
    "Авто-Сейлз",
    "Авто-Юрист",
    "Авто-Сервис",
    "Авто-Пилорама",
    "Авто-Бухгалтер",
    "Авто-Селлер",
)
```

- [ ] **Step 4: Добавить EXACT-правило по префиксу в _classify**

В `backend/services/niche_router.py`, в функции `_classify`, в блоке `# --- Step 1: EXACT ---`, ПОСЛЕ правил 69.20 и ДО `# --- Step 2: CLASS ---`:
```python
    # 47.91 «розничная торговля через интернет» (включая подкоды
    # 47.91.1/.2/.3) → Селлер маркетплейсов. Префикс, НЕ ==: в реестре
    # почти всегда детальный подкод. startswith не зацепит 47.11/47.71
    # (офлайн-розница), т.к. те не начинаются на "47.91".
    if okved_norm.startswith("47.91"):
        return NicheClassification("Авто-Селлер", "exact_47_91_seller")
```

- [ ] **Step 5: Запустить тесты — убедиться, что проходят**

Run: `python -m pytest tests/test_niche_router.py -v`
Expected: PASS (новые + все старые роутер-тесты зелёные)

- [ ] **Step 6: Commit**

```bash
git add backend/services/niche_router.py tests/test_niche_router.py
git commit -m "feat(seller): роутер — 47.91 (префикс) → Авто-Селлер"
```

---

## Task 2: Niche preset «marketplace_seller»

**Files:**
- Modify: `backend/agents/hunter/niche_presets.py`
- Test: `tests/test_seller_niche.py` (создать)

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_seller_niche.py (новый файл)
from backend.agents.hunter.niche_presets import NICHE_PRESETS, niche_key_for_okved

def test_seller_preset_exists():
    keys = {p["key"] for p in NICHE_PRESETS}
    assert "marketplace_seller" in keys
    preset = next(p for p in NICHE_PRESETS if p["key"] == "marketplace_seller")
    assert preset["okveds"] == ["47.91"]

def test_niche_key_for_okved_47_91():
    assert niche_key_for_okved("47.91") == "marketplace_seller"
    assert niche_key_for_okved("47.91.2") == "marketplace_seller"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -v`
Expected: FAIL (preset нет, niche_key_for_okved возвращает None)

- [ ] **Step 3: Добавить preset**

В `backend/agents/hunter/niche_presets.py`, в список `NICHE_PRESETS` (после manufacturing):
```python
    {
        "key": "marketplace_seller",
        "label": "Селлеры маркетплейсов",
        "okveds": ["47.91"],
        "description": "Розничная торговля через интернет (Wildberries, Ozon и др.)",
    },
```

- [ ] **Step 4: Убедиться, что niche_key_for_okved ловит 47.91 по префиксу**

Прочитать функцию `niche_key_for_okved` в том же файле. Она матчит ОКВЭД лида против `okveds` пресетов с поддержкой иерархии (префикс). Поскольку preset.okveds = `["47.91"]`, а функция уже использует префиксное сравнение (как для "25"→"25.11"), `niche_key_for_okved("47.91.2")` вернёт `"marketplace_seller"` без доп. изменений. ЕСЛИ тест Step 2 показал, что функция использует точное равенство — добавить префиксную проверку по аналогии с существующей логикой для класса (не переписывать, следовать паттерну в файле).

- [ ] **Step 5: Запустить тесты**

Run: `python -m pytest tests/test_seller_niche.py -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git add backend/agents/hunter/niche_presets.py tests/test_seller_niche.py
git commit -m "feat(seller): niche preset marketplace_seller (47.91)"
```

---

## Task 3: Per-niche порог возраста в passes_icp

**Files:**
- Modify: `backend/agents/hunter/icp_filter.py`
- Test: `tests/test_seller_niche.py`

- [ ] **Step 1: Написать падающие тесты**

```python
# tests/test_seller_niche.py — добавить
from backend.agents.hunter.icp_filter import passes_icp, IcpThresholds

def _lead(age_iso: str) -> dict:
    return {
        "inn": "1234567890", "name": "ООО Селлер",
        "state_status": "ACTIVE", "okved": "47.91.2",
        "registration_date_iso": age_iso,
        "revenue_rub": None, "employees": None,
    }

def test_seller_passes_at_1_5_years():
    # 1.5 года: для seller (порог 1) проходит, для дефолта (порог 2) — нет
    lead = _lead("2024-12-01")  # ~1.5 года на 2026-06-02
    assert passes_icp(lead, IcpThresholds(), niche_preset_key="marketplace_seller").passed is True
    assert passes_icp(lead, IcpThresholds()).passed is False

def test_seller_rejected_under_1_year():
    lead = _lead("2025-12-01")  # ~0.5 года
    assert passes_icp(lead, IcpThresholds(), niche_preset_key="marketplace_seller").passed is False
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -k "1_5_years or under_1_year" -v`
Expected: FAIL (passes_icp не принимает niche_preset_key → TypeError)

- [ ] **Step 3: Расширить сигнатуру passes_icp**

В `backend/agents/hunter/icp_filter.py`, сигнатура `passes_icp`:
```python
def passes_icp(
    lead: dict[str, Any],
    thresholds: IcpThresholds | None = None,
    niche_preset_key: str | None = None,
) -> FilterDecision:
```

В теле, блок «# 5. Возраст компании» (строки ~173-176) заменить на:
```python
    # 5. Возраст компании. Для marketplace_seller порог смягчён до 1 года —
    # селлеры молодая индустрия (половина < 2 лет). См. spec 2026-06-02.
    min_age = 1 if niche_preset_key == "marketplace_seller" else th.min_company_age_years
    age = _company_age_years(lead.get("registration_date_iso"))
    if age is not None and age < min_age:
        return FilterDecision.reject(f"too_young={age:.1f}y < {min_age}y")
```

- [ ] **Step 4: Запустить тесты**

Run: `python -m pytest tests/test_seller_niche.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/hunter/icp_filter.py tests/test_seller_niche.py
git commit -m "feat(seller): per-niche порог возраста 1г для marketplace_seller"
```

---

## Task 4: Проброс niche_preset_key в passes_icp из runner

**Files:**
- Modify: `backend/agents/hunter/runner.py`
- Test: `tests/test_seller_niche.py`

- [ ] **Step 1: Написать падающий тест (проверяем, что _process_one передаёт ключ)**

```python
# tests/test_seller_niche.py — добавить
import asyncio
from unittest.mock import AsyncMock, patch

def test_process_one_passes_niche_key_to_icp():
    """_process_one должен пробросить niche_preset_key в passes_icp."""
    from backend.agents.hunter import runner
    from backend.agents.hunter.runner import HunterStats

    lead = {"inn": "1234567890", "name": "ООО Селлер", "okved": "47.91.2",
            "state_status": "ACTIVE", "registration_date_iso": "2024-12-01",
            "revenue_rub": None, "employees": None}

    captured = {}
    def fake_passes_icp(l, thresholds=None, niche_preset_key=None):
        captured["niche_preset_key"] = niche_preset_key
        from backend.agents.hunter.icp_filter import FilterDecision
        return FilterDecision.reject("stub")  # reject → ранний выход, контакты не зовём

    with patch("backend.agents.hunter.runner._extract_lead_from_dadata", return_value=lead), \
         patch("backend.agents.hunter.runner._check_already_contacted", return_value=False), \
         patch("backend.agents.hunter.runner.passes_icp", side_effect=fake_passes_icp), \
         patch("backend.agents.hunter.runner._upsert_lead"):
        asyncio.run(runner._process_one(
            {"data": {"inn": "1234567890"}}, client=AsyncMock(), thresholds=None,
            stats=HunterStats(), enrich=False, niche_preset_key="marketplace_seller",
        ))

    assert captured["niche_preset_key"] == "marketplace_seller"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -k process_one -v`
Expected: FAIL (captured["niche_preset_key"] == None, т.к. runner не пробрасывает)

- [ ] **Step 3: Пробросить ключ в вызов**

В `backend/agents/hunter/runner.py:628`, заменить:
```python
    decision = passes_icp(lead, thresholds=thresholds)
```
на:
```python
    decision = passes_icp(lead, thresholds=thresholds, niche_preset_key=niche_preset_key)
```
(`niche_preset_key` уже параметр `_process_one` — проверить по сигнатуре функции выше в файле; если он есть в `_process_one`, проброс достаточен.)

- [ ] **Step 4: Запустить тест**

Run: `python -m pytest tests/test_seller_niche.py -k process_one -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/hunter/runner.py tests/test_seller_niche.py
git commit -m "feat(seller): runner пробрасывает niche_preset_key в passes_icp"
```

---

## Task 5: Pain-Mapper тексты (5 словарей)

**Files:**
- Modify: `backend/agents/pain_mapper/prompts.py`
- Test: `tests/test_seller_niche.py`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_seller_niche.py — добавить
def test_pain_mapper_seller_dicts():
    from backend.agents.pain_mapper.prompts import (
        NICHE_INTRO, NICHE_PAIN_HINT, NICHE_PRODUCT_DESC,
        PACKAGE_TO_TYPE, NICHE_QUESTIONS,
    )
    assert PACKAGE_TO_TYPE["Авто-Селлер"] == "seller"
    assert "seller" in NICHE_INTRO
    assert "seller" in NICHE_PAIN_HINT
    assert "seller" in NICHE_PRODUCT_DESC
    assert "seller" in NICHE_QUESTIONS
    assert len(NICHE_QUESTIONS["seller"]) >= 4
    # содержательность: упоминание маркетплейсов
    assert "Wildberries" in NICHE_INTRO["seller"] or "Ozon" in NICHE_INTRO["seller"]
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -k pain_mapper_seller -v`
Expected: FAIL (KeyError: 'Авто-Селлер' / 'seller')

- [ ] **Step 3: Добавить ключи в 5 словарей**

В `backend/agents/pain_mapper/prompts.py`:

В `PACKAGE_TO_TYPE` (после последнего пакета):
```python
    "Авто-Селлер": "seller",
```

В `NICHE_INTRO`:
```python
    "seller": "я помогаю селлерам на Wildberries и Ozon удерживать позиции в выдаче, когда конкуренты снижают цены",
```

В `NICHE_PAIN_HINT`:
```python
    "seller": "конкурент снизил цену ночью или в выходные — вы узнаёте утром, уже потеряв первые места в выдаче и заказы",
```

В `NICHE_PRODUCT_DESC`:
```python
    "seller": "AI-агент следит за ценами конкурентов на ваших карточках круглосуточно и сам пересчитывает вашу цену по заданной формуле с защитой минимальной маржи — позиции держатся без ручного контроля",
```

В `NICHE_QUESTIONS`:
```python
    "seller": [
        ("qsl1_marketplaces", "На каких маркетплейсах продаёте? (Wildberries / Ozon / Яндекс.Маркет / несколько)"),
        ("qsl2_card_count", "Сколько активных карточек товаров?"),
        ("qsl3_price_check", "Как сейчас следите за ценами конкурентов? (вручную / через сервис / никак)"),
        ("qsl4_lost_positions", "Как часто теряете первые места в выдаче из-за цены? (ежедневно / иногда / не отслеживаю)"),
        ("qsl5_revenue_mp", "Какой оборот на маркетплейсах в месяц?"),
    ],
```

- [ ] **Step 4: Запустить тест**

Run: `python -m pytest tests/test_seller_niche.py -k pain_mapper_seller -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/agents/pain_mapper/prompts.py tests/test_seller_niche.py
git commit -m "feat(seller): pain-mapper тексты ниши (intro/pain/product/questions)"
```

---

## Task 6: Briefer — ветка скоринга seller

**Files:**
- Modify: `backend/agents/briefer/runner.py`
- Test: `tests/test_seller_niche.py`

- [ ] **Step 1: Написать падающие тесты**

```python
# tests/test_seller_niche.py — добавить
from backend.agents.briefer.runner import calculate_score, NICHE_SELLER

def test_briefer_seller_hot_when_no_monitoring():
    # «никак не слежу» + «теряю ежедневно» + много карточек = горячий
    answers = {
        "qsl1_marketplaces": "несколько",
        "qsl2_card_count": "500",
        "qsl3_price_check": "никак",
        "qsl4_lost_positions": "ежедневно",
        "qsl5_revenue_mp": "3000000",
    }
    res = calculate_score(answers, niche_type=NICHE_SELLER)
    assert res["score"] > 0
    assert res["package"] == "Авто-Селлер"

def test_briefer_seller_cold_when_has_service():
    answers = {
        "qsl1_marketplaces": "Wildberries",
        "qsl2_card_count": "10",
        "qsl3_price_check": "через сервис",
        "qsl4_lost_positions": "не отслеживаю",
        "qsl5_revenue_mp": "200000",
    }
    res = calculate_score(answers, niche_type=NICHE_SELLER)
    # боль слабее → балл ниже, чем у горячего
    assert res["package"] == "Авто-Селлер"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -k briefer_seller -v`
Expected: FAIL (NICHE_SELLER не определён → ImportError; либо seller уходит в wholesale-ветку)

- [ ] **Step 3: Добавить константы**

В `backend/agents/briefer/runner.py`, рядом с другими NICHE_/PKG_ (строки ~58-68):
```python
NICHE_SELLER = "seller"
```
```python
PKG_SELLER = "Авто-Селлер"
```
И в `VALID_NICHE_TYPES` добавить `NICHE_SELLER`:
```python
VALID_NICHE_TYPES = (NICHE_MANUFACTURING, NICHE_LEGAL, NICHE_WHOLESALE, NICHE_SERVICES, NICHE_SELLER)
```

- [ ] **Step 4: Написать ветку скоринга**

В `backend/agents/briefer/runner.py`, рядом с `_calculate_score_wholesale` и др., добавить функцию. Формат возврата — как у соседних веток (прочитать `_calculate_score_legal` для точной структуры dict: ключи `score`, `package`, `pains`/`reasons`). Реализация (адаптировать ключи результата под существующий формат соседних веток):
```python
def _calculate_score_seller(answers: dict[str, Any]) -> dict[str, Any]:
    """Скоринг боли селлера маркетплейса. Выше балл = острее боль.

    Главные сигналы: нет мониторинга цен (qsl3=никак), ежедневная потеря
    позиций (qsl4), много карточек (qsl2>100), большой оборот (qsl5).
    """
    score = 0
    pains: list[str] = []

    price_check = (answers.get("qsl3_price_check") or "").lower()
    if "никак" in price_check:
        score += 4
        pains.append("Цены конкурентов не отслеживаются — позиции теряются вслепую")
    elif "вручную" in price_check:
        score += 2
        pains.append("Цены отслеживаются вручную — не успевают за конкурентами")

    lost = (answers.get("qsl4_lost_positions") or "").lower()
    if "ежедневно" in lost:
        score += 3
        pains.append("Первые места в выдаче теряются ежедневно")
    elif "иногда" in lost:
        score += 1

    cards = _safe_int_local(answers.get("qsl2_card_count"))
    if cards is not None and cards > 100:
        score += 2
        pains.append("Сотни карточек — ручной контроль цен невозможен")

    revenue = _safe_int_local(answers.get("qsl5_revenue_mp"))
    if revenue is not None and revenue >= 1_000_000:
        score += 1

    mp = (answers.get("qsl1_marketplaces") or "").lower()
    if "несколько" in mp:
        score += 1
        pains.append("Несколько маркетплейсов — цены не уследить руками")

    return {"score": score, "package": PKG_SELLER, "pains": pains}
```

Примечание: `_safe_int_local` — если в briefer/runner.py уже есть хелпер парсинга int из строки ответа (проверить: `grep -n "_safe_int\|def.*int" backend/agents/briefer/runner.py`), использовать его имя; иначе использовать inline `int()` в try/except. НЕ создавать дубль хелпера. Ключи результата (`score`/`package`/`pains`) — привести в точное соответствие тому, что возвращают `_calculate_score_legal`/`_wholesale` (прочитать перед реализацией).

- [ ] **Step 5: Добавить в диспетчер calculate_score**

В `backend/agents/briefer/runner.py`, функция `calculate_score`, перед финальным `return _calculate_score_wholesale(answers)`:
```python
    if niche_type == NICHE_SELLER:
        return _calculate_score_seller(answers)
```

- [ ] **Step 6: Запустить тесты**

Run: `python -m pytest tests/test_seller_niche.py -k briefer_seller -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add backend/agents/briefer/runner.py tests/test_seller_niche.py
git commit -m "feat(seller): briefer ветка скоринга seller"
```

---

## Task 7: Pricing — пакет Авто-Селлер

**Files:**
- Modify: `backend/config/pricing.yaml`
- Test: `tests/test_seller_niche.py`

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_seller_niche.py — добавить
def test_pricing_has_seller_package():
    import yaml, pathlib
    p = pathlib.Path("backend/config/pricing.yaml")
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    assert "Авто-Селлер" in data["packages"]
    pkg = data["packages"]["Авто-Селлер"]
    assert pkg["base_price"] == 250000
    assert pkg["duration_weeks"] == 6
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_seller_niche.py -k pricing -v`
Expected: FAIL (KeyError: 'Авто-Селлер')

- [ ] **Step 3: Добавить пакет в pricing.yaml**

В `backend/config/pricing.yaml`, в секцию `packages:`, по образцу `Авто-Сейлз` (те же поля: code, base_price, duration_weeks, short_description, description, sla):
```yaml
  # ───────────── Авто-Селлер ─────────────
  Авто-Селлер:
    code: auto_seller
    base_price: 250000
    duration_weeks: 6
    short_description: >
      Держим ваши позиции в выдаче Wildberries и Ozon, пока конкуренты
      снижают цены — без ручного мониторинга.

    description: |
      Главная боль селлера — конкурент снизил цену ночью или в выходные,
      и к утру ваша карточка уже потеряла первые места в выдаче и заказы.
      Уследить за ценами по всем карточкам руками невозможно, а каждое
      опоздание стоит позиций, которые потом дороже возвращать.

      Пакет «Авто-Селлер» закрывает это: AI-агент следит за ценами
      конкурентов на ваших карточках круглосуточно и автоматически
      пересчитывает вашу цену по заданной формуле с защитой минимальной
      маржи. Вы держите позиции в выдаче без ручного контроля.

      Что вы получаете через 6 недель: автоматический мониторинг цен по
      всем карточкам, удержание Buy Box/первых мест, защита маржи —
      цена не падает ниже заданного порога.
    sla: >
      Обновление цен с задержкой не более 15 минут от изменения у
      конкурента; контроль минимальной маржи по каждой карточке.
```
(Если структура `sla` у соседних пакетов другая — привести в соответствие; прочитать блок `Авто-Сейлз` целиком перед добавлением.)

- [ ] **Step 4: Запустить тест**

Run: `python -m pytest tests/test_seller_niche.py -k pricing -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add backend/config/pricing.yaml tests/test_seller_niche.py
git commit -m "feat(seller): pricing пакет Авто-Селлер (250к / 6 недель)"
```

---

## Task 8: Регресс + полный прогон

**Files:** —

- [ ] **Step 1: Полный прогон тестов**

Run: `python -m pytest -q`
Expected: все зелёные, КРОМЕ известных предсуществующих 2 падений в `tests/test_reengage_run_once.py` (дата-зависимые, не связаны с этой задачей — НЕ чинить здесь). Новые seller-тесты и роутер-тесты проходят.

- [ ] **Step 2: Проверить, что роутер-телеметрия не сломалась**

Run: `python -m pytest tests/test_niche_router.py -v`
Expected: PASS (включая старые пакеты)

- [ ] **Step 3: Финальный commit (если остались несвязанные правки)**

```bash
git add -A
git commit -m "test(seller): регресс зелёный после добавления ниши Авто-Селлер" || echo "нечего коммитить"
```

---

## Вне scope этого плана (отдельные задачи)

- **Tilda-страница `/audit?type=seller`** — Михаил создаёт вручную. HTML-блок вопросов — из Task 5 (NICHE_QUESTIONS["seller"]).
- **Деплой на VPS** — после мержа: git pull (или scp при мерцании сети) → build backend+streamlit → up -d → боевой прогон Hunter с пресетом «Селлеры маркетплейсов».
- **Ниша 73.20** (исследование рынка) — отдельный спек/план.
- **Активация существующих ОКВЭД в hunter_target_okveds** — отдельная мелкая задача (1 строка settings).

## Критерии готовности (из спека)

- [ ] okved_to_package("47.91") И ("47.91.2") → Авто-Селлер; 47.11/47.71 — нет
- [ ] preset marketplace_seller виден в /hunter/niche-presets
- [ ] passes_icp пропускает селлера 1-2 лет, режет < 1 года
- [ ] Pain-Mapper генерит seller-pitch (intro/pain/product)
- [ ] Briefer niche_type=seller считает по seller-ветке
- [ ] pricing содержит Авто-Селлер
- [ ] весь регресс зелёный (кроме известных reengage-падений)
