# Единый трекинг источника трафика по воронкам приёма заявок

**Дата:** 2026-07-06
**Статус:** дизайн подтверждён, ожидает ревью spec
**Подход:** А — единый источник-трекер, HTML-формы и HMAC не трогаем

## Проблема

В проекте две параллельные воронки приёма заявок:

1. **Рассылка (email Pain-Mapper):** ссылки `/f/roi` → `/f/audit` (статические HTML в
   `/var/www/forms/`, HMAC-подпись в URL) → webhooks `/webhooks/roi-tilda`,
   `/webhooks/audit-tilda`. Заявка с ИНН обновляет карточку лида (`enrichment.audit_submissions`,
   `roi_submissions`). **Уведомлений оператору НЕТ.**

2. **Витрина (`aidigitalservice.ru`, достроена 2026-07-06):** `/form.html` → `/audit.html`
   (без HMAC) → webhook `/webhooks/audit-site`. С ИНН → карточка лида (через
   `process_audit_async`), без ИНН → `inbound_leads`. **Уведомления есть**
   (Telegram+email через `notify_operator`).

**Симптом (кейс Салавата, 2026-07-06):** Михаил прошёл по ссылке из письма, заполнил
аудит `/f/audit` (ИНН 5957013158, ниша assistant), увидел «Спасибо, пришлю на почту».
Заявка **легла в карточку РС-Софт** (`enrichment.audit_submissions`, стадия
`under_qualified`) — то есть НЕ потерялась. Но:
- уведомление в Telegram/email **не пришло** (старый `audit-tilda` не зовёт `notify_operator`);
- было неочевидно, **где искать** заявку и **из какого канала** она пришла.

**Бизнес-цель шире одной починки.** Скоро появятся ещё каналы: контент-агент публикует
видео в TikTok/Instagram/VK, оттуда пойдёт трафик на витрину. Нужно **видеть источник
каждой заявки в Inbox**, чтобы понимать, какой канал даёт больше лидов, и куда вкладывать
силы. Все каналы (соцсети, рассылка, прямой заход) ведут на витрину/формы с UTM-меткой.

## Цель

1. Про **каждую** заявку (из письма ИЛИ с витрины ИЛИ из соцсетей) приходит уведомление
   оператору (Telegram+email) — с указанием источника.
2. В Streamlit-Inbox видно **источник** каждой заявки (🌐 Витрина / ✉️ Рассылка /
   🎵 TikTok / 📷 Instagram / 🅥 VK / прочее).
3. Архитектура принимает новый источник **без переделки** — добавить канал = добавить
   строку в справочник меток.

## Границы (что НЕ трогаем — гарантия малого риска)

- HTML-формы `/f/roi`, `/f/audit` (в `/var/www/forms/`) — без изменений.
- HMAC-подписи (`audit_hmac_secret`, `backend/core/audit_signing.py`).
- Ссылки в письмах: `roi_calculator_url`, `audit_url`, `_personalize_url` в
  `pain_mapper/runner.py` — без изменений (кроме проброса utm через ROI-редирект, см. ниже).
- Действующие рассылки Pain-Mapper.
- **Схему БД — миграций НЕТ.** Источник пишем в существующие JSONB-поля:
  `InboundLead.utm` (уже есть) и `Lead.enrichment.audit_submissions[].utm_source`.

## Архитектура

### Компонент 1 — нормализатор источника (новый)

**Файл:** `backend/services/traffic_source.py`

```
def normalize_source(utm: dict, *, fallback_utm: dict | None = None) -> str
```

- Читает `utm.get("utm_source")`, приводит к нижнему регистру, отдаёт **чистую метку**
  из whitelist каналов.
- Whitelist (канон → человекочитаемое в UI формирует уже UI-слой):

  | utm_source (raw) | метка (canon) |
  |------------------|---------------|
  | пусто / `site` / `direct` | `site` |
  | `ai_sdr` | `email` |
  | `tiktok` | `tiktok` |
  | `instagram` | `instagram` |
  | `vk` | `vk` |
  | `roi_redirect` | **наследование** (см. ниже) |
  | иное непустое | возвращаем raw как есть (не теряем неизвестный канал) |

- **Наследование для `roi_redirect`:** это не канал, а внутренний переход ROI→audit.
  Если в `fallback_utm` (первоначальный utm, проброшенный через редирект) есть
  осмысленный источник — берём его. Иначе → `site`.
- Чистая функция, без БД и сети. Тестируется изолированно.

### Компонент 2 — правки в 3 webhook'а

Во всех трёх (`roi-tilda`, `audit-tilda`, `audit-site`):

1. Собрать `utm = {k: v for k, v in data.items() if k.startswith("utm_")}`
   (эталон уже есть в `audit-site`, строка 835).
2. `source = normalize_source(utm)`.
3. **Сохранить источник:**
   - `audit-site`: ветка inbound (`InboundLead.utm`) — уже сохраняет utm; добавить в неё
     нормализованный `source` для единообразия рендера.
   - Ветка «лид с ИНН» (`process_audit_async`, зовут все три webhook): добавить
     `utm_source` в каждую запись `audit_submissions[]` / `roi_submissions[]`. Правка в
     `briefer/runner.py` — принять необязательный `utm_source` и положить рядом с сабмишном.
   - **Факт по коду:** `roi-tilda` и `audit-tilda` в `InboundLead` НЕ пишут вообще — они
     работают только по существующему лиду (по ИНН), а `lead_not_found` возвращают без
     сохранения. Значит источник для них хранится ТОЛЬКО в
     `audit_submissions[]`/`roi_submissions[]` через `process_audit_async`. Inbound-ветки
     у них нет — и мы её не добавляем (см. замечание ниже).
4. **Уведомление** `notify_operator(subject, body)` с источником в теле:
   - `roi-tilda`: `«ROI-расчёт · <источник> · <имя/email>»`
   - `audit-tilda`: `«Аудит · <источник> · <имя> (ИНН …)»`
   - `audit-site`: уже шлёт — добавить источник в текст.
   - Изолированный try/except: падение уведомления НЕ валит приём заявки
     (правило idempotent-send).

**Замечание про `audit-tilda`/`roi-tilda` и inbound:** сейчас они при `lead_not_found`
НЕ создают inbound (в отличие от `audit-site`, где это фикс C1). В рамках подхода А это
поведение **не меняем** — задача про источник+уведомления, не про перенос C1 на старые
webhooks. Если заявка из письма приходит по ИНН, которого нет в базе, `audit-tilda`
по-прежнему вернёт `lead_not_found`; но теперь хотя бы **уведомление** об этом прилетит,
и оператор увидит факт. (Перенос C1-fallback на старые webhooks — возможный следующий шаг,
вне этого spec.)

### Компонент 3 — проброс первоисточника через ROI-редирект

Чтобы `roi_redirect` наследовал первоначальный `utm_source` (например `ai_sdr` из письма),
переход с ROI-формы на страницу аудита должен пробрасывать исходный `utm_source` как
доп. параметр (например `utm_orig=ai_sdr`), а webhook аудита передаёт его в
`normalize_source(..., fallback_utm=...)`. Правка — в JS ROI-формы `/f/roi` (в статике
форм) и/или в формировании audit-URL. **Это единственное касание форм** и оно аддитивное
(добавляем параметр, ничего не ломаем). Если проброс технически неудобен — деградируем
к `site` для roi_redirect (аналитика чуть грубее, но воронка цела).

### Компонент 4 — UI (Streamlit, тонкий слой)

- **Вкладка «📨 Входящие холодные»:** рядом с email — бейдж источника из
  `inbound.utm.utm_source` (эмодзи+подпись). Маппинг canon→эмодзи живёт в UI (рендер),
  сами данные приходят из API.
- **Вкладка «📋 Inbox» (лиды с ИНН):** в карточке лида, в блоке `audit_submissions`,
  показать источник последнего сабмишна.
- Тонкий UI: UI только рисует; никакой бизнес-логики меток в Streamlit
  (нормализация — на бэке).
- **YAGNI:** сводный счётчик «с витрины: N · рассылка: M · соцсети: K» — НЕ в этой
  итерации (можно добавить позже отдельной задачей).

## Поток данных

```
Канал (письмо/витрина/соцсеть)
   │  ссылка с utm_source=<канал>
   ▼
Форма (/f/audit | /audit.html | /f/roi)
   │  POST с utm_* в payload
   ▼
Webhook (audit-tilda | audit-site | roi-tilda)
   │  utm = собрать utm_*  →  source = normalize_source(utm)
   ├── ИНН валиден → process_audit_async → карточка лида
   │        audit_submissions[].utm_source = source
   └── ИНН нет     → InboundLead.utm = utm
   │
   ├── notify_operator("... · <source> · ...")   [Telegram + email]
   ▼
Streamlit Inbox / Входящие холодные → бейдж источника
```

## Обработка ошибок

- `normalize_source` не бросает: неизвестный источник → raw-строка; пустой → `site`.
- Уведомления в изолированном try/except (по каналу) — приём заявки не валится.
- Отсутствие `utm_*` в payload — норма (прямой заход): source = `site`.

## Конфликт по ИНН — почему его нет

Витринный `audit-site` и рассылочный `audit-tilda` при валидном ИНН зовут **одну и ту же**
`process_audit_async`, которая ищет/обновляет лид **по ключу ИНН**. Один ИНН из двух
каналов → **одна карточка**, данные накапливаются в `audit_submissions[]` (каждая запись
со своей меткой источника). Это не дубль, а корректное слияние + именно та атрибуция
(«лид пришёл из N каналов»), которую мы хотим. Дубли inbound защищены проверкой по email
(статус NEW/QUALIFIED) в `_save_audit_inbound`.

## Тестирование (TDD, тесты первыми; asyncio.run + sqlite in-memory — паттерн проекта)

`tests/test_traffic_source.py`:
- `ai_sdr → email`, `tiktok → tiktok`, `instagram/vk`, пусто → `site`, неизвестный → raw.
- `roi_redirect` + fallback `ai_sdr` → `email`; `roi_redirect` без fallback → `site`.

Правки webhook (по одному тесту на webhook):
- `utm_source` сохраняется (в `inbound.utm` или `audit_submissions`);
- `notify_operator` вызван (мок) с источником в subject/body;
- падение `notify_operator` не роняет ответ webhook (200/202 всё равно).

## Объём

- 1 новый модуль (`traffic_source.py`) + тесты.
- Правки в 3 webhook (`webhooks.py`) + `briefer/runner.py` (принять utm_source).
- Аддитивный проброс utm через ROI-редирект (1 касание статики форм).
- UI: бейдж источника в 2 вкладках Streamlit.
- **Миграций БД нет.** Риск малый: HTML-формы, HMAC, действующие рассылки не трогаем.

## Связанные документы / память

- `project_funnel_stage1_authorized` — Этап 1 воронки (витрина audit-site).
- `feedback_webhook_hmac_architecture` — HMAC-подпись audit-URL.
- `feedback_thin_ui` — тонкий UI / толстый API.
- `feedback_idempotent_send_pattern` — уведомления не валят приём.
- `project_content_factory_design_20260702` — контент-агент (будущий соц-трафик).
