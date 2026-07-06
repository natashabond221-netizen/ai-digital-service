# Единый трекинг источника трафика — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Показывать источник каждой заявки (витрина / рассылка / соцсети) в Inbox и слать уведомление оператору из всех трёх webhook.

**Architecture:** Новый чистый модуль `traffic_source.normalize_source()` нормализует `utm_source` в канон-метку. Три webhook (`roi-tilda`, `audit-tilda`, `audit-site`) читают utm, сохраняют источник в существующие JSONB-поля (`InboundLead.utm`, `audit_submissions[]/roi_submissions[]`) и зовут `notify_operator` с источником. Streamlit рисует бейдж. Формы, HMAC, рассылки и схему БД не трогаем.

**Tech Stack:** Python 3.11, FastAPI, SQLAlchemy, loguru, Streamlit. Тесты — `asyncio.run` + sqlite in-memory (в проекте нет pytest-asyncio).

## Global Constraints

- **Миграций БД НЕТ** — источник пишется только в существующие JSONB-поля `InboundLead.utm` и `Lead.enrichment.*_submissions[]`.
- **Не трогать:** HTML-формы `/f/roi`, `/f/audit`, HMAC (`audit_signing.py`, `audit_hmac_secret`), ссылки в письмах (`roi_calculator_url`, `audit_url`), действующие рассылки Pain-Mapper.
- **Тонкий UI:** нормализация меток только на бэке; Streamlit лишь рендерит (маппинг canon→эмодзи — в UI-слое, это рендер, не логика).
- **Уведомления не валят приём:** каждый `notify_operator` в своём try/except; ошибка не роняет ответ webhook.
- **Тесты первыми (TDD).** Запуск: `cd <repo> && python -m pytest <path> -v`.
- **Канон-метки:** `site`, `email`, `tiktok`, `instagram`, `vk`; неизвестный непустой utm_source → raw как есть; `roi_redirect` → наследование первоисточника, иначе `site`.
- **utm_source из письма Pain-Mapper = `ai_sdr`** (уже проставляется), маппится в канон `email`.
- Ветку коммитов сверять перед каждым commit (`git rev-parse --abbrev-ref HEAD` = `main`); в сессии были гонки с параллельным деревом.

---

### Task 1: Модуль normalize_source

**Files:**
- Create: `backend/services/traffic_source.py`
- Test: `tests/test_traffic_source.py`

**Interfaces:**
- Produces: `normalize_source(utm: dict, *, fallback_utm: dict | None = None) -> str` — возвращает канон-метку. Используется всеми тремя webhook.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_traffic_source.py
from backend.services.traffic_source import normalize_source


def test_empty_utm_is_site():
    assert normalize_source({}) == "site"
    assert normalize_source({"utm_source": ""}) == "site"


def test_known_channels_canon():
    assert normalize_source({"utm_source": "ai_sdr"}) == "email"
    assert normalize_source({"utm_source": "tiktok"}) == "tiktok"
    assert normalize_source({"utm_source": "instagram"}) == "instagram"
    assert normalize_source({"utm_source": "vk"}) == "vk"
    assert normalize_source({"utm_source": "site"}) == "site"
    assert normalize_source({"utm_source": "direct"}) == "site"


def test_case_insensitive():
    assert normalize_source({"utm_source": "TikTok"}) == "tiktok"
    assert normalize_source({"utm_source": "AI_SDR"}) == "email"


def test_unknown_source_kept_raw():
    assert normalize_source({"utm_source": "telegram_ads"}) == "telegram_ads"


def test_roi_redirect_inherits_fallback():
    assert normalize_source(
        {"utm_source": "roi_redirect"},
        fallback_utm={"utm_source": "ai_sdr"},
    ) == "email"


def test_roi_redirect_without_fallback_is_site():
    assert normalize_source({"utm_source": "roi_redirect"}) == "site"
    assert normalize_source(
        {"utm_source": "roi_redirect"}, fallback_utm={},
    ) == "site"
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_traffic_source.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'backend.services.traffic_source'`

- [ ] **Step 3: Реализовать модуль**

```python
# backend/services/traffic_source.py
"""Нормализация источника трафика (utm_source) в канон-метку.

Все webhook'и приёма заявок (roi-tilda, audit-tilda, audit-site) зовут
normalize_source, чтобы показать оператору и в Inbox, откуда пришёл лид:
витрина / холодная рассылка / соцсети. Чистая функция — без БД и сети.
"""
from __future__ import annotations

# raw utm_source (lowercase) → канон-метка. Неизвестный источник не теряем —
# возвращаем как есть (см. normalize_source), чтобы новый канал был виден.
_CANON: dict[str, str] = {
    "": "site",
    "site": "site",
    "direct": "site",
    "ai_sdr": "email",       # письма Pain-Mapper проставляют utm_source=ai_sdr
    "tiktok": "tiktok",
    "instagram": "instagram",
    "vk": "vk",
}


def normalize_source(utm: dict, *, fallback_utm: dict | None = None) -> str:
    """Вернуть канон-метку источника по utm.

    Args:
        utm: словарь utm-полей заявки (ключи utm_source, utm_medium, ...).
        fallback_utm: utm первоисточника (для roi_redirect — utm письма/канала,
            проброшенный через ROI→audit переход). Используется только когда
            utm_source == 'roi_redirect'.

    Returns:
        Канон-метка: 'site' | 'email' | 'tiktok' | 'instagram' | 'vk' |
        либо сырой utm_source для неизвестного канала.
    """
    raw = (utm.get("utm_source") or "").strip().lower()

    # roi_redirect — не канал, а внутренний переход ROI→audit. Берём
    # первоисточник из fallback_utm, иначе считаем прямым заходом на витрину.
    if raw == "roi_redirect":
        if fallback_utm:
            return normalize_source(fallback_utm)
        return "site"

    if raw in _CANON:
        return _CANON[raw]
    return raw  # неизвестный источник — не теряем, показываем как есть
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_traffic_source.py -v`
Expected: PASS (6 тестов)

- [ ] **Step 5: Commit**

```bash
git rev-parse --abbrev-ref HEAD   # должно быть main
git add backend/services/traffic_source.py tests/test_traffic_source.py
git commit -m "feat(funnel): normalize_source — канон-метка источника трафика

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: process_audit_async принимает utm_source

**Files:**
- Modify: `backend/agents/briefer/runner.py` (сигнатуры `process_audit_async` ~1003, `process_audit` ~885, сборка `submission` ~944)
- Test: `tests/test_briefer_utm_source.py`

**Interfaces:**
- Consumes: —
- Produces: `process_audit_async(db, inn, raw_answers, submitted_at=None, niche_type=None, utm_source=None)` и `process_audit(db, inn, raw_answers, submitted_at=None, niche_type=None, utm_source=None)`. Запись `audit_submissions[]` получает ключ `"utm_source"`.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_briefer_utm_source.py
import asyncio
from tests.conftest import make_test_db  # см. существующий паттерн фикстур в проекте
from backend.agents.briefer import runner
from backend.db.models import Lead, LeadStage


def _seed_lead(db, inn="7708000000"):
    lead = Lead(inn=inn, name="Тест", stage=LeadStage.ENRICHED, source="test",
                enrichment={})
    db.add(lead)
    db.commit()
    return lead


def test_audit_submission_records_utm_source():
    db = make_test_db()
    _seed_lead(db)
    asyncio.run(runner.process_audit_async(
        db=db, inn="7708000000",
        raw_answers={"ql1_docs_per_month": "50", "ql2_hours": "8"},
        submitted_at="2026-07-06T10:00:00+00:00",
        niche_type="legal", utm_source="email",
    ))
    lead = db.get(Lead, "7708000000")
    subs = lead.enrichment["audit_submissions"]
    assert subs[-1]["utm_source"] == "email"


def test_audit_submission_utm_source_defaults_none():
    db = make_test_db()
    _seed_lead(db, inn="7708000001")
    asyncio.run(runner.process_audit_async(
        db=db, inn="7708000001",
        raw_answers={"ql1_docs_per_month": "50", "ql2_hours": "8"},
        submitted_at="2026-07-06T10:00:00+00:00",
        niche_type="legal",
    ))
    lead = db.get(Lead, "7708000001")
    assert lead.enrichment["audit_submissions"][-1].get("utm_source") is None
```

> Примечание для исполнителя: если `tests/conftest.py` не содержит `make_test_db`, используй существующий в проекте паттерн (sqlite in-memory + `register_sqlite_json_merge` + `Base.metadata.create_all`). Найди пример: `grep -rl "register_sqlite_json_merge" tests/`. Сид-лид должен быть в НЕ-терминальной стадии (`ENRICHED`), иначе стадия не сменится и запись всё равно добавится — важно только наличие ключа `utm_source`.

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_briefer_utm_source.py -v`
Expected: FAIL — `TypeError: process_audit_async() got an unexpected keyword argument 'utm_source'`

- [ ] **Step 3: Реализовать**

3a. В `process_audit` (~885) добавить параметр в сигнатуру:
```python
def process_audit(
    db: Session,
    inn: str,
    raw_answers: dict[str, Any],
    submitted_at: str | None = None,
    niche_type: str | None = None,
    utm_source: str | None = None,
) -> dict[str, Any]:
```

3b. В сборке `submission` (~944) добавить ключ:
```python
    submission = {
        "submitted_at": submitted_at,
        "raw_answers": briefing["raw_answers"],
        "score": briefing["score"],
        "recommended_package": briefing["recommended_package"],
        "urgency": briefing["urgency"],
        "key_pains": briefing["key_pains"],
        "briefing_summary": briefing["briefing_summary"],
        "version": briefing["version"],
        "utm_source": utm_source,
    }
```

3c. В `process_audit_async` (~1003) добавить параметр в сигнатуру и проброс в вызов `process_audit`:
```python
async def process_audit_async(
    db: Session,
    inn: str,
    raw_answers: dict[str, Any],
    submitted_at: str | None = None,
    niche_type: str | None = None,
    utm_source: str | None = None,
) -> dict[str, Any]:
```
Найти внутри тела вызов `process_audit(...)` и добавить `utm_source=utm_source` в его аргументы. (Если async-версия дублирует логику вместо вызова process_audit — добавить ключ `"utm_source": utm_source` в её сборку `submission` так же, как в 3b.)

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_briefer_utm_source.py -v`
Expected: PASS (2 теста)

- [ ] **Step 5: Прогнать смежные тесты briefer (регресс)**

Run: `python -m pytest tests/ -k briefer -v`
Expected: PASS (существующие тесты не сломаны — параметр необязательный)

- [ ] **Step 6: Commit**

```bash
git rev-parse --abbrev-ref HEAD
git add backend/agents/briefer/runner.py tests/test_briefer_utm_source.py
git commit -m "feat(funnel): process_audit пишет utm_source в audit_submissions

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: audit-site шлёт источник в уведомлениях + сохраняет в inbound

**Files:**
- Modify: `backend/api/webhooks.py` — функция `audit_site_webhook` (~905-1033), ветки с `_notify_operator` (~1002, 1010, 1026) и вызов `process_audit_async` (~990); `_save_audit_inbound` (~911)
- Test: `tests/test_audit_site_source.py`

**Interfaces:**
- Consumes: `normalize_source` (Task 1), `process_audit_async(..., utm_source=...)` (Task 2)
- Produces: —

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_audit_site_source.py
import asyncio
from unittest.mock import AsyncMock, patch
from tests.conftest import make_test_db
from backend.api import webhooks


class _Req:
    def __init__(self, data):
        self._data = data
        self.query_params = {}
    async def form(self): return self._data
    async def body(self): return b""
    @property
    def headers(self): return {"content-type": "application/x-www-form-urlencoded"}


def test_audit_site_notify_includes_source():
    db = make_test_db()
    captured = {}

    async def fake_notify(subject, body):
        captured["subject"] = subject
        captured["body"] = body

    data = {"email": "x@gmail.com", "type": "legal",
            "utm_source": "tiktok", "ql1": "50"}
    with patch.object(webhooks, "_notify_operator", new=fake_notify), \
         patch.object(webhooks, "_check_mx", new=AsyncMock(return_value=True)), \
         patch.object(webhooks, "_rate_ok", new=lambda *a, **k: True):
        asyncio.run(webhooks.audit_site_webhook(_Req(data), db=db))
    assert "tiktok" in captured["body"].lower()
```

> Примечание: точные имена внутренних хелперов (`_check_mx`, `_rate_ok`) свериться в `webhooks.py` перед написанием — подставить реальные (`grep -n "def _" backend/api/webhooks.py`). Цель теста — доказать, что `normalize_source` результат попал в тело уведомления.

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_audit_site_source.py -v`
Expected: FAIL — в теле уведомления нет "tiktok"

- [ ] **Step 3: Реализовать**

3a. В начале `audit_site_webhook`, сразу после сбора `data`, вычислить источник (utm уже собирается — строка `utm = {k: v ...}` есть; если нет в этой функции, добавить):
```python
    from backend.services.traffic_source import normalize_source
    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    source = normalize_source(utm)
```

3b. Пробросить `utm_source=source` в вызов `process_audit_async` (~990):
```python
        result = await process_audit_async(db=db, inn=inn_raw, raw_answers=raw_answers,
                                           niche_type=niche or niche_form,
                                           utm_source=source)
```

3c. Добавить источник в тело каждого `_notify_operator` в этой функции. Пример для ветки «ИНН известен» (~1010):
```python
        await _notify_operator(
            "Аудит с сайта (ИНН известен)",
            f"Источник: {source}\nИНН: {inn_raw}\nEmail: {email}\nНиша: {niche or niche_form}\n"
            "Лид в leads после аудита (BRIEFED/UNDER_QUALIFIED). ТЗ — по кнопке.",
        )
```
Аналогично добавить `f"Источник: {source}\n"` в начало body для веток «ИНН ещё не в базе» (~1002), «нужен ИНН» (~1026) и «duplicate».

3d. В `_save_audit_inbound` (~911) — прокинуть source в `utm`, чтобы UI показал бейдж. Изменить сигнатуру, добавив `source: str = "site"`, и при создании `InboundLead` положить `utm={"utm_source": source}`. Обновить оба вызова `_save_audit_inbound(...)` в `audit_site_webhook`, передав `source=source`.

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_audit_site_source.py -v`
Expected: PASS

- [ ] **Step 5: Регресс webhook**

Run: `python -m pytest tests/ -k "audit_site or webhook" -v`
Expected: PASS (существующие тесты audit-site целы)

- [ ] **Step 6: Commit**

```bash
git rev-parse --abbrev-ref HEAD
git add backend/api/webhooks.py tests/test_audit_site_source.py
git commit -m "feat(funnel): audit-site — источник в уведомлении и inbound.utm

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: roi-tilda и audit-tilda шлют уведомление с источником

**Files:**
- Modify: `backend/api/webhooks.py` — `roi_tilda_webhook` (~155-250) и `audit_tilda_webhook` (~663-743)
- Test: `tests/test_tilda_webhooks_notify.py`

**Interfaces:**
- Consumes: `normalize_source` (Task 1), `_notify_operator` (webhooks.py), `process_audit_async(..., utm_source=...)` (Task 2)
- Produces: —

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_tilda_webhooks_notify.py
import asyncio
from unittest.mock import patch
from tests.conftest import make_test_db
from backend.api import webhooks
from backend.db.models import Lead, LeadStage


class _Req:
    def __init__(self, data, qs=None):
        self._data = data
        self.query_params = qs or {}
    async def form(self): return self._data
    async def body(self): return b""
    @property
    def headers(self): return {"content-type": "application/x-www-form-urlencoded"}


def _seed(db, inn):
    db.add(Lead(inn=inn, name="Т", stage=LeadStage.ENRICHED, source="t", enrichment={}))
    db.commit()


def test_audit_tilda_notifies_with_source(monkeypatch):
    db = make_test_db()
    _seed(db, "7708000010")
    captured = {}

    async def fake_notify(subject, body):
        captured["body"] = body

    # HMAC-проверку и извлечение подменяем, чтобы дойти до notify
    with patch.object(webhooks, "_notify_operator", new=fake_notify), \
         patch("backend.core.audit_signing.verify", return_value=(True, "ok")):
        data = {"inn": "7708000010", "type": "legal", "sig": "x", "exp": "9999999999",
                "utm_source": "instagram"}
        asyncio.run(webhooks.audit_tilda_webhook(_Req(data), db=db))
    assert "instagram" in captured["body"].lower()
```

> Примечание: audit-tilda сейчас НЕ зовёт `_notify_operator` вообще — тест падает именно поэтому. Точный способ обхода HMAC свериться с кодом; если проще передать валидную подпись — используй `backend.core.audit_signing.sign`. Сид-лид обязателен (иначе `lead_not_found` до notify).

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_tilda_webhooks_notify.py -v`
Expected: FAIL — `_notify_operator` не вызван, "instagram" нет в body (KeyError/AssertionError)

- [ ] **Step 3: Реализовать**

3a. В `audit_tilda_webhook`, после успешной HMAC-проверки и перед/после `process_audit_async` (~728), вычислить источник и пробросить:
```python
    from backend.services.traffic_source import normalize_source
    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    source = normalize_source(utm)

    result = await process_audit_async(
        db=db, inn=inn, raw_answers=raw_answers,
        submitted_at=submitted_at, niche_type=niche_type,
        utm_source=source,
    )
    try:
        await _notify_operator(
            "Аудит (рассылка/форма)",
            f"Источник: {source}\nИНН: {inn}\nНиша: {niche_type}\n"
            f"Статус: {result.get('status')} · стадия: {result.get('new_stage')}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("audit-tilda notify упал: {!r}", exc)
```

3b. В `roi_tilda_webhook`, после успешной записи `roi_submissions` и перед `return` (~250), добавить источник и уведомление:
```python
    from backend.services.traffic_source import normalize_source
    source = normalize_source({k: v for k, v in data.items() if k.startswith("utm_")})
    try:
        await _notify_operator(
            "ROI-расчёт (рассылка/форма)",
            f"Источник: {source}\nИНН: {inn}\nROI: {submission['computed_roi_rub']}\n"
            f"Хочет встречу: {submission['wants_meeting']}",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("roi-tilda notify упал: {!r}", exc)
```
(roi-tilda не пишет utm в лид — у него нет своей записи под источник кроме уведомления; roi_submissions структуру не трогаем, чтобы не расширять scope.)

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_tilda_webhooks_notify.py -v`
Expected: PASS

- [ ] **Step 5: Регресс**

Run: `python -m pytest tests/ -k "tilda or webhook" -v`
Expected: PASS

- [ ] **Step 6: Commit**

```bash
git rev-parse --abbrev-ref HEAD
git add backend/api/webhooks.py tests/test_tilda_webhooks_notify.py
git commit -m "feat(funnel): roi-tilda и audit-tilda шлют уведомление с источником

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 5: Проброс первоисточника через ROI-редирект (наследование roi_redirect)

**Files:**
- Modify: `frontend/forms/roi.html` (JS-редирект ROI→audit, ~строка 283 `fetch(form.action...)` и формирование audit-URL) — АДДИТИВНО добавить `utm_orig` в URL перехода
- Modify: `backend/api/webhooks.py` — `audit_tilda_webhook` и `audit_site_webhook`: читать `utm_orig` из data и передавать как `fallback_utm` в `normalize_source`
- Test: `tests/test_roi_redirect_inherits.py`

**Interfaces:**
- Consumes: `normalize_source(utm, fallback_utm=...)` (Task 1)
- Produces: —

> ЗАМЕЧАНИЕ О ГРАНИЦАХ: это единственное касание HTML-форм — аддитивное (добавляем query-параметр `utm_orig`, ничего не удаляем/не меняем в логике submit). Если при исполнении окажется, что ROI-форма формирует audit-URL на бэкенде (не в JS), правку делать там. Если проброс технически неудобен — деградировать: НЕ трогать форму, оставить `roi_redirect → site` (Task 1 это уже поддерживает), и этот Task свести к комментарию в spec. Решение зафиксировать в коммите.

- [ ] **Step 1: Написать падающий тест (backend-часть — приём utm_orig)**

```python
# tests/test_roi_redirect_inherits.py
import asyncio
from unittest.mock import patch
from tests.conftest import make_test_db
from backend.api import webhooks
from backend.db.models import Lead, LeadStage


class _Req:
    def __init__(self, data):
        self._data = data
        self.query_params = {}
    async def form(self): return self._data
    async def body(self): return b""
    @property
    def headers(self): return {"content-type": "application/x-www-form-urlencoded"}


def test_audit_tilda_roi_redirect_inherits_orig():
    db = make_test_db()
    db.add(Lead(inn="7708000020", name="Т", stage=LeadStage.ENRICHED,
                source="t", enrichment={}))
    db.commit()
    captured = {}

    async def fake_notify(subject, body):
        captured["body"] = body

    with patch.object(webhooks, "_notify_operator", new=fake_notify), \
         patch("backend.core.audit_signing.verify", return_value=(True, "ok")):
        data = {"inn": "7708000020", "type": "legal", "sig": "x", "exp": "9999999999",
                "utm_source": "roi_redirect", "utm_orig": "ai_sdr"}
        asyncio.run(webhooks.audit_tilda_webhook(_Req(data), db=db))
    # roi_redirect + utm_orig=ai_sdr → источник email (наследование)
    assert "email" in captured["body"].lower()
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_roi_redirect_inherits.py -v`
Expected: FAIL — body содержит "roi_redirect"/"site", не "email"

- [ ] **Step 3: Реализовать backend-часть**

В `audit_tilda_webhook` и `audit_site_webhook` заменить вычисление источника на вариант с fallback:
```python
    utm = {k: v for k, v in data.items() if k.startswith("utm_")}
    fallback = {"utm_source": data.get("utm_orig")} if data.get("utm_orig") else None
    source = normalize_source(utm, fallback_utm=fallback)
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_roi_redirect_inherits.py -v`
Expected: PASS

- [ ] **Step 5: Реализовать frontend-часть (аддитивно)**

В `frontend/forms/roi.html` найти, где формируется URL перехода на audit-страницу (после расчёта ROI, кнопка «Получить план»). Добавить в этот URL параметр `utm_orig`, взяв текущий `utm_source` из query страницы:
```javascript
// при формировании ссылки на audit: пробросить исходный источник
const params = new URLSearchParams(location.search);
const orig = params.get('utm_source');
if (orig && orig !== 'roi_redirect') {
  auditUrl += (auditUrl.includes('?') ? '&' : '?') + 'utm_orig=' + encodeURIComponent(orig);
}
```
(Точное место вставки — рядом с существующим построением audit-URL. Не менять логику submit/HMAC.)

- [ ] **Step 6: Commit**

```bash
git rev-parse --abbrev-ref HEAD
git add backend/api/webhooks.py frontend/forms/roi.html tests/test_roi_redirect_inherits.py
git commit -m "feat(funnel): roi_redirect наследует первоисточник через utm_orig

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 6: UI-бейдж «Источник» в Streamlit

**Files:**
- Modify: `frontend/streamlit_app.py` — `render_inbound` (~1297, вкладка «Входящие холодные») и `render_lead_details` (~620, блок audit_submissions в Inbox)
- Test: `tests/test_source_badge.py`

**Interfaces:**
- Consumes: `inbound.utm.utm_source` (из Task 3), `audit_submissions[].utm_source` (из Task 2/3)
- Produces: `source_badge(canon: str) -> str` — чистая функция форматирования (эмодзи+подпись), в UI-модуле

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_source_badge.py
from frontend.streamlit_app import source_badge


def test_known_badges():
    assert "Витрина" in source_badge("site")
    assert "Рассылка" in source_badge("email")
    assert "TikTok" in source_badge("tiktok")
    assert "Instagram" in source_badge("instagram")
    assert "VK" in source_badge("vk")


def test_unknown_source_shown_raw():
    assert "telegram_ads" in source_badge("telegram_ads")


def test_empty_is_site():
    assert "Витрина" in source_badge("")
    assert "Витрина" in source_badge(None)
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `python -m pytest tests/test_source_badge.py -v`
Expected: FAIL — `ImportError: cannot import name 'source_badge'`

- [ ] **Step 3: Реализовать source_badge**

В `frontend/streamlit_app.py` рядом с другими хелперами добавить:
```python
# Маппинг канон-метки источника (backend/services/traffic_source.py) в
# человекочитаемый бейдж. Тонкий UI: только рендер, логику меток не дублируем.
_SOURCE_BADGES = {
    "site": "🌐 Витрина",
    "email": "✉️ Рассылка",
    "tiktok": "🎵 TikTok",
    "instagram": "📷 Instagram",
    "vk": "🅥 VK",
}


def source_badge(canon: str | None) -> str:
    """Бейдж источника для Inbox. Неизвестный канал показываем сырым."""
    if not canon:
        return _SOURCE_BADGES["site"]
    return _SOURCE_BADGES.get(canon, f"🔗 {canon}")
```

- [ ] **Step 4: Запустить — убедиться, что проходит**

Run: `python -m pytest tests/test_source_badge.py -v`
Expected: PASS

- [ ] **Step 5: Вставить бейдж в рендер (визуальная часть, без теста)**

5a. В `render_inbound` (~1297), в строке заголовка каждой заявки (где сейчас `f"{email} · {type} · ROI —"`), добавить бейдж:
```python
        src = (it.get("utm") or {}).get("utm_source")
        badge = source_badge(src)
        # ... в expander label добавить f" · {badge}"
```

5b. В `render_lead_details` (~620), в блоке где рендерятся `audit_submissions`, для последнего сабмишна показать `source_badge(sub.get("utm_source"))`.

> Примечание: API `/inbound` должен отдавать поле `utm`. Свериться (`grep -n "utm" backend/api/inbound.py`) — если не отдаёт, добавить `utm` в сериализацию ответа (одна строка в Pydantic-модели/словаре ответа). Это входит в этот Task.

- [ ] **Step 6: Синтаксис-проверка UI**

Run: `python -c "import ast; ast.parse(open('frontend/streamlit_app.py').read()); print('OK')"`
Expected: OK

- [ ] **Step 7: Commit**

```bash
git rev-parse --abbrev-ref HEAD
git add frontend/streamlit_app.py backend/api/inbound.py tests/test_source_badge.py
git commit -m "feat(funnel): UI-бейдж источника в Inbox и Входящих холодных

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 7: Финальная проверка и деплой-заметка

**Files:**
- Modify: `docs/superpowers/plans/2026-07-06-traffic-source-tracking.md` (отметить выполненное — опционально)

- [ ] **Step 1: Прогнать весь новый набор тестов**

Run: `python -m pytest tests/test_traffic_source.py tests/test_briefer_utm_source.py tests/test_audit_site_source.py tests/test_tilda_webhooks_notify.py tests/test_roi_redirect_inherits.py tests/test_source_badge.py -v`
Expected: ВСЕ PASS

- [ ] **Step 2: Регресс всего проекта**

Run: `python -m pytest tests/ -q`
Expected: без НОВЫХ падений (сверить с baseline — в проекте есть заранее известные красные тесты reengage, см. память `project_techdebt_tests_and_migration`).

- [ ] **Step 3: Деплой-заметка (для ручного применения на VPS)**

Записать в конце плана порядок деплоя:
1. `git pull origin main` на VPS
2. `docker compose -f docker-compose.prod.yml build backend streamlit`
3. `docker compose -f docker-compose.prod.yml up -d backend imap-listener streamlit`
4. E2E-проверка: POST на `/webhooks/audit-site` с `utm_source=tiktok` → уведомление в Telegram содержит «tiktok» → заявка в «Входящие холодные» с бейджем 🎵 TikTok.

Миграций БД НЕТ — шаг alembic не нужен.

---

## Self-Review

**Spec coverage:**
- Компонент 1 (traffic_source) → Task 1 ✅
- Компонент 2 (3 webhook: чтение utm + сохранение + notify) → Task 3 (audit-site) + Task 4 (roi/audit-tilda) ✅
- Компонент 3 (проброс через ROI-редирект) → Task 5 ✅
- briefer/runner принять utm_source → Task 2 ✅
- Компонент 4 (UI-бейдж 2 вкладки) → Task 6 ✅
- Тестирование (traffic_source + по webhook) → Tasks 1,3,4,5 + финал Task 7 ✅
- Миграций нет → соблюдено во всех задачах ✅

**Placeholder scan:** код в каждом шаге реальный; оговорки про сверку имён хелперов помечены как «свериться», не как заглушки логики. Приемлемо.

**Type consistency:** `normalize_source(utm, *, fallback_utm=None)` — единая сигнатура в Tasks 1,3,4,5. `process_audit_async(..., utm_source=None)` — единая в Tasks 2,3,4. `source_badge(canon)` — Task 6. Ключ записи `utm_source` — единый в Tasks 2,3,6. Согласовано.
