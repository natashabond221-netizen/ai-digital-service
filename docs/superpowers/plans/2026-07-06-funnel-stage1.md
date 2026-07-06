# Воронка сайта Этап 1 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Закрыть разрыв воронки после «Посчитать выгоду»: CTA → аудит, надёжные уведомления (Telegram+email), логи приёма — чтобы лиды (случай Салавата) не терялись.

**Architecture:** Новый публичный эндпоинт `/webhooks/audit-site` (без HMAC, ИНН опционален) переиспользует Briefer-скоринг. Telegram-уведомления выносятся в отдельный модуль `backend/services/notify.py` (не зависящий от outreach-heartbeat) и подключаются к приёму заявок. Frontend: CTA-кнопка в ROI-модалке + перенос готовой `audit.html` на витрину без HMAC.

**Tech Stack:** FastAPI (async), SQLAlchemy, Pydantic, httpx, ванильный JS (виджет форм), pytest (asyncio.run — в проекте нет pytest-asyncio).

## Global Constraints

- Тесты async вызываются через `asyncio.run(...)` — pytest-asyncio НЕ установлен.
- Локальный backend порт 8001; прод env `/etc/ai-sdr/.env`; VPS тянет `main`.
- Роль по умолчанию — советник; на Этап 1 дано разовое разрешение (память `project_funnel_stage1_authorized`).
- Тонкий UI, толстый API: вся логика в FastAPI, JS форм только собирает/шлёт.
- Никаких секретов в HTML/браузер (audit-site — БЕЗ HMAC-секрета, защита rate-limit+MX).
- Существующий `/webhooks/audit-tilda` (HMAC, для писем) НЕ трогать — нужен для outreach.
- Коммиты уходят на активную ветку → переносить на `main` cherry-pick'ом.

---

## File Structure

- Create `backend/services/notify.py` — переиспользуемый `send_telegram_alert(message)` + `notify_operator(subject, body)` (email+telegram). Одна ответственность: доставка операторских уведомлений.
- Modify `backend/agents/outreach/heartbeat.py` — `_send_telegram` заменить на импорт из `notify.py` (DRY, убрать дубль).
- Modify `backend/api/webhooks.py` — `_notify_operator` → делегирует в `notify.notify_operator`; добавить `logger.info` на вход/исход cold-lead; новый эндпоинт `/webhooks/audit-site`.
- Create `tests/test_notify.py` — тесты notify (telegram вызывается, падение канала не глушит другой).
- Create `tests/test_audit_site_webhook.py` — тесты нового эндпоинта (ветка ИНН/без ИНН/rate-limit/mx/дубль).
- Modify `frontend/site/form.html` — CTA-кнопка в #roiModal.
- Modify `frontend/site/assets/form-cold.js` — сборка URL `/audit.html?type=<ниша>`.
- Create `frontend/site/audit.html` — версия аудита без HMAC (на базе `forms/audit.html`).
- Create `frontend/site/assets/form-audit.js` — отправка аудита на `/webhooks/audit-site`.
- Modify `frontend/site/index.html` — bump версий если понадобится (css/js кеш).

---

### Task 1: Модуль уведомлений `notify.py` (email + telegram)

**Files:**
- Create: `backend/services/notify.py`
- Test: `tests/test_notify.py`

**Interfaces:**
- Produces:
  - `async def send_telegram_alert(message: str) -> bool` — POST в Telegram Bot API; False если токены не заданы/ошибка.
  - `async def notify_operator(subject: str, body: str) -> None` — шлёт в email (EmailUnisenderChannel на `settings.cold_lead_notify_email`) И telegram; каждый канал в своём try/except, падение одного не мешает другому.
- Consumes: `settings.alerts_telegram_bot_token`, `settings.alerts_telegram_chat_id`, `settings.cold_lead_notify_email`; `EmailUnisenderChannel`, `ChannelRecipient`.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_notify.py
import asyncio
from unittest.mock import AsyncMock, patch
from backend.services import notify


def test_send_telegram_alert_no_tokens_returns_false():
    with patch.object(notify.settings, "alerts_telegram_bot_token", None), \
         patch.object(notify.settings, "alerts_telegram_chat_id", None):
        assert asyncio.run(notify.send_telegram_alert("hi")) is False


def test_notify_operator_calls_both_channels():
    with patch.object(notify, "send_telegram_alert", new=AsyncMock(return_value=True)) as tg, \
         patch("backend.services.notify.EmailUnisenderChannel") as EmailCls:
        EmailCls.return_value.send = AsyncMock()
        asyncio.run(notify.notify_operator("subj", "body"))
        tg.assert_awaited_once()
        EmailCls.return_value.send.assert_awaited_once()


def test_notify_operator_email_failure_does_not_block_telegram():
    with patch.object(notify, "send_telegram_alert", new=AsyncMock(return_value=True)) as tg, \
         patch("backend.services.notify.EmailUnisenderChannel") as EmailCls:
        EmailCls.return_value.send = AsyncMock(side_effect=RuntimeError("smtp down"))
        # не должно бросить
        asyncio.run(notify.notify_operator("subj", "body"))
        tg.assert_awaited_once()  # telegram всё равно вызван
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_notify.py -q`
Expected: FAIL (module `backend.services.notify` not found)

- [ ] **Step 3: Реализовать модуль**

```python
# backend/services/notify.py
"""Операторские уведомления: email (UniSender) + Telegram. Переиспользуется
приёмом заявок (cold-lead, audit-site) и outreach-heartbeat. Каждый канал
изолирован — падение одного не глушит другой и не валит вызывающий код."""
from __future__ import annotations

import httpx
from loguru import logger

from backend.core.settings import settings
from backend.channels.base import ChannelRecipient
from backend.channels.email_unisender import EmailUnisenderChannel


async def send_telegram_alert(message: str) -> bool:
    """Один POST к Telegram Bot API. False если не настроен/упал."""
    if not (settings.alerts_telegram_bot_token and settings.alerts_telegram_chat_id):
        logger.info("Telegram-токены не настроены — алерт только в лог: {}", message[:80])
        return False
    url = f"https://api.telegram.org/bot{settings.alerts_telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json={
                "chat_id": settings.alerts_telegram_chat_id,
                "text": message,
                "disable_web_page_preview": True,
            })
        if r.status_code != 200:
            logger.warning("Telegram HTTP {}: {}", r.status_code, r.text[:200])
            return False
        return True
    except httpx.HTTPError as e:
        logger.warning("Telegram отправка упала: {}", e)
        return False


async def notify_operator(subject: str, body: str) -> None:
    """Уведомление оператору о новой заявке — email + Telegram. Оба канала
    независимы (свой try/except), любая ошибка гасится: приём заявки не валим."""
    text = f"{subject}\n\n{body}"
    try:
        await send_telegram_alert(text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("notify_operator telegram упал: {}", exc)
    try:
        channel = EmailUnisenderChannel()
        recipient = ChannelRecipient(inn="", name="Оператор", email=settings.cold_lead_notify_email)
        await channel.send(recipient, subject, body)
    except Exception as exc:  # noqa: BLE001
        logger.warning("notify_operator email упал: {}", exc)
```

Импорты подтверждены по webhooks.py: `ChannelRecipient` из `backend.channels.base`, `EmailUnisenderChannel` из `backend.channels.email_unisender`.

- [ ] **Step 4: Запустить тесты — убедиться, что проходят**

Run: `.venv/bin/pytest tests/test_notify.py -q`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/services/notify.py tests/test_notify.py
git commit -m "feat(notify): переиспользуемый notify_operator (email+telegram)"
```

---

### Task 2: Подключить notify к cold-lead + логи приёма

**Files:**
- Modify: `backend/api/webhooks.py` (`_notify_operator` → делегирует; `logger.info` в `cold_lead_webhook`)
- Modify: `backend/agents/outreach/heartbeat.py` (`_send_telegram` → импорт из notify)

**Interfaces:**
- Consumes: `notify.notify_operator`, `notify.send_telegram_alert` (Task 1).

- [ ] **Step 1: Заменить тело `_notify_operator` в webhooks.py на делегирование**

Найти `async def _notify_operator(subject: str, body: str) -> None:` (≈ строка 778) и заменить тело на:

```python
async def _notify_operator(subject: str, body: str) -> None:
    """Делегирует в общий notify_operator (email + Telegram). См. notify.py."""
    from backend.services.notify import notify_operator as _n
    await _n(subject, body)
```

- [ ] **Step 2: Добавить логи в `cold_lead_webhook`**

В начале `cold_lead_webhook` (после `raw, data = await _parse_payload(request)` и извлечения email) добавить лог входа; перед каждым `return ColdLeadOut(...)` — лог исхода. Пример входа (вставить после определения `email` и `inn_raw`):

```python
    logger.info(
        "cold-lead приём: email_domain={} has_inn={}",
        (email.split("@")[-1] if "@" in email else "?"), bool(inn_raw),
    )
```

И перед возвратами добавить `logger.info("cold-lead исход: status={}", "<значение>")` соответственно (`accepted_branch_a`, `accepted_branch_b`, `duplicate`, `rejected_mx`, `rejected_rate_limit`). Конкретно:
- перед `return ColdLeadOut(status="rejected_rate_limit")` → `logger.info("cold-lead исход: rejected_rate_limit ip={}", ip)`
- перед `return ColdLeadOut(status="rejected_mx")` → `logger.info("cold-lead исход: rejected_mx email={}", email)`
- перед веткой A return → `logger.info("cold-lead исход: accepted_branch_a inn={}", inn_raw)`
- перед `duplicate` return → `logger.info("cold-lead исход: duplicate email={}", email)`
- перед веткой B финальным return → `logger.info("cold-lead исход: accepted_branch_b id={}", str(row.id))`

- [ ] **Step 3: Убрать дубль `_send_telegram` в heartbeat.py**

Заменить `async def _send_telegram(...)` (≈ строка 152) на импорт-реэкспорт:

```python
from backend.services.notify import send_telegram_alert as _send_telegram
```

(удалить старую реализацию функции; вызовы `_send_telegram(message)` в файле остаются рабочими.)

- [ ] **Step 4: Прогнать существующие тесты cold-lead и heartbeat**

Run: `.venv/bin/pytest tests/test_cold_lead_webhook.py tests/test_notify.py -q`
Expected: PASS (существующие cold-lead тесты не сломаны; notify зелёные)

Проверить, что heartbeat импортируется:
Run: `.venv/bin/python -c "import backend.agents.outreach.heartbeat"`
Expected: без ошибок.

- [ ] **Step 5: Commit**

```bash
git add backend/api/webhooks.py backend/agents/outreach/heartbeat.py
git commit -m "feat(funnel): cold-lead уведомления через notify + логи приёма; DRY telegram"
```

---

### Task 3: Эндпоинт `/webhooks/audit-site` (backend)

**Files:**
- Modify: `backend/api/webhooks.py` (новый эндпоинт + Pydantic-ответ)
- Test: `tests/test_audit_site_webhook.py`

**Interfaces:**
- Consumes: `_parse_payload`, `_rate_ok`, `has_mx_record`, `resolve_niche_by_inn`, `process_audit_async`, `compute_cold_roi`, `InboundLead`, `InboundStatus`, `_notify_operator`, `settings.cold_lead_rate_limit_per_min`.
- Produces: `POST /webhooks/audit-site` → `AuditSiteOut(status, computed_roi_rub, inbound_id, lead_inn)`.

Логика (без HMAC):
1. probe `test=test` → 200 `{"status":"probe_ok"}`.
2. email обязателен (400 если нет).
3. rate-limit по IP → `rejected_rate_limit`.
4. MX-проверка → `rejected_mx`.
5. niche из поля `type`; ИНН из поля `inn` (опционально).
6. Разделить служебные поля от ответов аудита (как cold-lead: `SERVICE` set).
7. **ИНН валиден** → `resolve_niche_by_inn` → `process_audit_async(db, inn, raw_answers, niche_type=niche)` → status `accepted_inn`, lead_inn.
8. **Нет ИНН** → дедуп по email (NEW/QUALIFIED); создать/обновить `InboundLead` (roi_answers = ответы аудита, niche_type=niche) → status `accepted_inbound`, inbound_id.
9. `_notify_operator("Аудит с сайта", ...)` в конце.
10. `logger.info` вход/исход.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/test_audit_site_webhook.py
from __future__ import annotations
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def client():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _override():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = _override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_probe_returns_200(client):
    r = client.post("/webhooks/audit-site", data={"test": "test"})
    assert r.status_code == 200
    assert r.json()["status"] == "probe_ok"


def test_missing_email_400(client):
    r = client.post("/webhooks/audit-site", data={"type": "legal", "qa1": "x"})
    assert r.status_code == 400


def test_no_inn_creates_inbound(client):
    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()):
        r = client.post("/webhooks/audit-site",
                        data={"email": "lead@realmail.ru", "type": "legal",
                              "ql1_docs_per_month": "60"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_inbound"
    assert body["inbound_id"]


def test_rejected_mx(client):
    with patch("backend.api.webhooks.has_mx_record", return_value=False), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()):
        r = client.post("/webhooks/audit-site",
                        data={"email": "x@nodomain.zzz", "type": "legal"})
    assert r.json()["status"] == "rejected_mx"
```

Примечание: фикстура скопирована из паттерна `tests/test_cold_lead_webhook.py` (sqlite in-memory + `register_sqlite_json_merge` + override `get_db` из `backend.api.leads`).

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `.venv/bin/pytest tests/test_audit_site_webhook.py -q`
Expected: FAIL (404 — эндпоинта нет)

- [ ] **Step 3: Реализовать эндпоинт**

Добавить рядом с `cold_lead_webhook` в `backend/api/webhooks.py`:

```python
class AuditSiteOut(BaseModel):
    """Ответ аудита с витрины (без HMAC)."""
    status: str  # probe_ok | accepted_inn | accepted_inbound | duplicate | rejected_mx | rejected_rate_limit
    computed_roi_rub: int | None = None
    inbound_id: str | None = None
    lead_inn: str | None = None


@router.post("/audit-site", response_model=AuditSiteOut)
async def audit_site_webhook(
    request: Request, db: Session = Depends(get_db)
) -> AuditSiteOut:
    """Аудит с сайта-витрины (холодный трафик, БЕЗ HMAC). ИНН опционален.

    Есть ИНН → leads через Briefer (BRIEFED/UNDER_QUALIFIED). Нет → inbound_leads.
    Защита: rate-limit по IP + MX-проверка email (как cold-lead)."""
    raw, data = await _parse_payload(request)
    if data.get("test") == "test" and len(data) <= 2:
        return AuditSiteOut(status="probe_ok")

    email = (data.get("email") or "").strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="email_required")

    ip = request.client.host if request.client else "unknown"
    inn_raw = (data.get("inn") or "").strip()
    logger.info("audit-site приём: email_domain={} has_inn={}",
                email.split("@")[-1] if "@" in email else "?", bool(inn_raw))

    if not _rate_ok(ip, settings.cold_lead_rate_limit_per_min):
        logger.info("audit-site исход: rejected_rate_limit ip={}", ip)
        return AuditSiteOut(status="rejected_rate_limit")
    if not has_mx_record(email):
        logger.info("audit-site исход: rejected_mx email={}", email)
        return AuditSiteOut(status="rejected_mx")

    niche_form = (data.get("type") or "").strip().lower() or None
    SERVICE = {"email", "inn", "name", "phone", "type", "test", "submitted_at"}
    raw_answers = {k: v for k, v in data.items()
                   if k not in SERVICE and not k.startswith("utm_")}
    inn_valid = inn_raw.isdigit() and len(inn_raw) in (10, 12)

    if inn_valid:
        niche, _okved = await resolve_niche_by_inn(inn_raw, name=data.get("name"))
        await process_audit_async(db=db, inn=inn_raw, raw_answers=raw_answers,
                                  niche_type=niche or niche_form)
        await _notify_operator(
            "Аудит с сайта (ИНН известен)",
            f"ИНН: {inn_raw}\nEmail: {email}\nНиша: {niche or niche_form}\n"
            "Лид в leads после аудита (BRIEFED/UNDER_QUALIFIED). ТЗ — по кнопке.",
        )
        logger.info("audit-site исход: accepted_inn inn={}", inn_raw)
        return AuditSiteOut(status="accepted_inn", lead_inn=inn_raw)

    # Без ИНН → inbound_leads, оператор квалифицирует вручную
    roi = compute_cold_roi(niche_form, raw_answers)
    existing = db.scalars(
        select(InboundLead).where(
            InboundLead.email == email,
            InboundLead.status.in_([InboundStatus.NEW, InboundStatus.QUALIFIED]),
        )
    ).first()
    if existing:
        existing.roi_answers = raw_answers
        existing.computed_roi_rub = roi
        db.commit()
        await _notify_operator("Аудит с сайта (нужен ИНН)",
                               f"Email: {email}\nНиша: {niche_form}\n(обновлён existing inbound)")
        logger.info("audit-site исход: duplicate email={}", email)
        return AuditSiteOut(status="duplicate", computed_roi_rub=roi, inbound_id=str(existing.id))

    row = InboundLead(email=email, phone=data.get("phone"), name=data.get("name"),
                      niche_type=niche_form, roi_answers=raw_answers,
                      computed_roi_rub=roi, utm={})
    db.add(row); db.commit(); db.refresh(row)
    await _notify_operator("Аудит с сайта (нужен ИНН)",
                           f"Email: {email}\nНиша: {niche_form}\nROI: {roi}")
    logger.info("audit-site исход: accepted_inbound id={}", str(row.id))
    return AuditSiteOut(status="accepted_inbound", computed_roi_rub=roi, inbound_id=str(row.id))
```

Проверить, что все имена (`compute_cold_roi`, `resolve_niche_by_inn`, `process_audit_async`, `has_mx_record`, `_rate_ok`, `InboundLead`, `InboundStatus`, `select`) уже импортированы в webhooks.py (cold-lead их использует). Если `compute_cold_roi`/`resolve_niche_by_inn`/`process_audit_async` не импортированы на уровне модуля — добавить импорт как в cold-lead (посмотреть, откуда их берёт `cold_lead_webhook`).

- [ ] **Step 4: Запустить тесты**

Run: `.venv/bin/pytest tests/test_audit_site_webhook.py -q`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/api/webhooks.py tests/test_audit_site_webhook.py
git commit -m "feat(funnel): /webhooks/audit-site — аудит с витрины без HMAC, ИНН опционален"
```

---

### Task 4: CTA-кнопка в ROI-модалке (frontend)

**Files:**
- Modify: `frontend/site/form.html` (кнопка в #roiModal)
- Modify: `frontend/site/assets/form-cold.js` (переход на /audit.html?type=)

**Interfaces:**
- Consumes: значение `#type` формы выгоды (ниша).

- [ ] **Step 1: Добавить кнопку в #roiModal (form.html)**

Найти блок `#roiModal` (после строки «Подробный расчёт … пришлём на вашу почту»). Добавить перед закрытием модалки:

```html
      <a class="btn btn-primary" id="roiToAudit" href="#" style="width:100%;margin-top:16px;">Получить точный план →</a>
```

- [ ] **Step 2: В form-cold.js проставлять href на /audit.html?type=<ниша>**

В обработчике, где открывается модалка (`modal.setAttribute('data-open','true')`), перед этим задать href кнопки:

```javascript
    var toAudit = document.getElementById('roiToAudit');
    if (toAudit) {
      var niche = (typeSel && typeSel.value) ? encodeURIComponent(typeSel.value) : '';
      toAudit.href = 'audit.html' + (niche ? ('?type=' + niche) : '');
    }
```

- [ ] **Step 3: Проверить синтаксис JS**

Run: `node --check frontend/site/assets/form-cold.js`
Expected: без ошибок

- [ ] **Step 4: Ручная проверка логики URL (node-скрипт)**

Run:
```bash
node -e "var t='legal'; console.log('audit.html'+(t?('?type='+encodeURIComponent(t)):''))"
```
Expected: `audit.html?type=legal`

- [ ] **Step 5: Commit**

```bash
git add frontend/site/form.html frontend/site/assets/form-cold.js
git commit -m "feat(funnel): CTA «Получить точный план» в ROI-модалке → audit.html"
```

---

### Task 5: Страница аудита на витрине без HMAC (frontend)

**Files:**
- Create: `frontend/site/audit.html` (на базе `frontend/forms/audit.html`)
- Create: `frontend/site/assets/form-audit.js`

**Interfaces:**
- Consumes: `?type=<ниша>` из URL; шлёт на `/webhooks/audit-site`.

- [ ] **Step 1: Скопировать forms/audit.html → site/audit.html и убрать HMAC**

```bash
cp frontend/forms/audit.html frontend/site/audit.html
```
Затем в `frontend/site/audit.html`:
- Удалить hidden-поля `utm_inn`, `exp`, `sig` (HMAC не нужен).
- Добавить видимое опциональное поле ИНН: `<input type="text" name="inn" placeholder="ИНН (если есть) — ускорит расчёт" inputmode="numeric">`.
- Добавить обязательное поле email: `<input type="email" name="email" required placeholder="Email для плана">` (если его нет).
- `action` формы оставить пустым (submit перехватывает JS) или `action="https://api.aidigitalservice.ru/webhooks/audit-site"`.
- Подключить `<script src="assets/form-audit.js?v=1"></script>` вместо старого HMAC-скрипта.
- Проверить, что подключён `assets/site.css` (для стилей). Если audit.html ссылается на assets из `forms/` — поправить пути на `site/assets`.

- [ ] **Step 2: Написать form-audit.js**

```javascript
// frontend/site/assets/form-audit.js — аудит витрины (без HMAC).
// Тонкий клиент: читает ?type=, показывает блок нужной ниши, шлёт на audit-site.
(function () {
  var form = document.getElementById('auditForm');
  if (!form) return;
  var params = new URL(document.URL).searchParams;
  var niche = (params.get('type') || '').trim().toLowerCase();

  // проставить hidden type + показать нужный блок ниши
  var typeField = form.querySelector('[name="type"]');
  if (typeField) typeField.value = niche;
  var blocks = document.querySelectorAll('.niche-block');
  for (var i = 0; i < blocks.length; i++) {
    blocks[i].style.display =
      (blocks[i].getAttribute('data-niche') === niche) ? '' : 'none';
  }

  form.addEventListener('submit', function (ev) {
    ev.preventDefault();
    var fd = new FormData(form);
    fetch('https://api.aidigitalservice.ru/webhooks/audit-site',
          { method: 'POST', body: fd })
      .then(function (r) { return r.json(); })
      .then(function (res) {
        // финальный экран — честное подтверждение
        form.innerHTML =
          '<h2>Готовим план 🚀</h2><p>Спасибо! Разберём ответы и пришлём ' +
          'расчёт и план на вашу почту.</p>';
      })
      .catch(function () {
        var e = document.getElementById('auditErr');
        if (e) e.style.display = 'block';
      });
  });
})();
```

Примечание: `type` в форме — hidden `<input type="hidden" name="type">`. Если в скопированной audit.html он был `utm_type` или иным именем, привести к `name="type"` (эндпоинт читает `data.get("type")`).

- [ ] **Step 3: Проверить синтаксис JS**

Run: `node --check frontend/site/assets/form-audit.js`
Expected: без ошибок

- [ ] **Step 4: Проверить, что HMAC-полей не осталось**

Run: `grep -nE "utm_inn|name=\"sig\"|name=\"exp\"" frontend/site/audit.html || echo "HMAC убран OK"`
Expected: `HMAC убран OK`

- [ ] **Step 5: Commit**

```bash
git add frontend/site/audit.html frontend/site/assets/form-audit.js
git commit -m "feat(funnel): страница аудита на витрине без HMAC → audit-site"
```

---

### Task 6: Полный прогон тестов + деплой

**Files:** (нет изменений кода — верификация)

- [ ] **Step 1: Прогнать все затронутые тесты**

Run: `.venv/bin/pytest tests/test_notify.py tests/test_audit_site_webhook.py tests/test_cold_lead_webhook.py tests/test_inbound_qualify.py -q`
Expected: все PASS

- [ ] **Step 2: Проверить импорт приложения**

Run: `.venv/bin/python -c "from backend.main import app; print('routes', len(app.routes))"`
Expected: без ошибок, число роутов на 1 больше прежнего (добавился audit-site)

- [ ] **Step 3: Перенести коммиты на main (cherry-pick) и push**

```bash
git log --oneline -6   # найти хеши Task1-5
git checkout main
git cherry-pick <hash1> <hash2> <hash3> <hash4> <hash5>
git push origin main
```

- [ ] **Step 4: Деплой на VPS (через веб-консоль Timeweb — вставляет Михаил)**

Backend (rebuild — менялся код):
```bash
cd ~/app && git pull origin main && docker compose -f docker-compose.prod.yml build backend && docker compose -f docker-compose.prod.yml up -d backend imap-listener
```
Витрина (статика):
```bash
sudo cp -r frontend/site/. /var/www/ai-sdr-site/ && echo "статика обновлена"
```

- [ ] **Step 5: E2E-проверка на проде**

- Снаружи: `curl -s -X POST https://api.aidigitalservice.ru/webhooks/audit-site -d "test=test"` → `{"status":"probe_ok"}`.
- Пройти в браузере: форма выгоды → «Получить точный план» → audit.html → отправить → проверить лид в БД (inbound_leads или leads) + уведомление в Telegram.

---

## Self-Review

**Spec coverage:** A (CTA) → Task 4; B (страница аудита) → Task 5; C (audit-site) → Task 3; D (уведомления Telegram+email) → Task 1+2; E (логи) → Task 2. Все части спека покрыты.

**Placeholder scan:** код во всех шагах реальный; пути/команды конкретны. Единственные «посмотреть в существующем файле» относятся к копированию проверенных паттернов (импорты, тест-фикстура БД) — это точечная сверка, не плейсхолдер логики.

**Type consistency:** `notify_operator`/`send_telegram_alert` (Task1) используются в Task2/3 с теми же сигнатурами. `AuditSiteOut` статусы согласованы между эндпоинтом (Task3) и тестами. `?type=` ↔ `data.get("type")` согласованы между form-audit.js (Task5), form-cold.js (Task4) и эндпоинтом (Task3).
