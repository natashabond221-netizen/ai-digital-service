# Re-engagement Agent — дизайн

**Дата:** 2026-05-25
**Спринт:** Sprint 12
**Статус:** реализовано (см. раздел [Изменения после реализации](#изменения-после-реализации))
**Базируется на:** Sprint 9 backlog (риск 1 «дыра после ROI») + новая боль «открыли, но не кликнули»

## Изменения после реализации

В ходе работы обнаружено, что Sprint 4 уже имеет endpoint `POST /webhooks/unisender` с X-Auth-Token авторизацией. Решено в **варианте C**: расширить существующий endpoint, добавив параллельную запись в `email_events` (см. план Task 6). Это меняет несколько решений ниже:

- **URL endpoint'а:** `POST /webhooks/unisender` (не `/unisender-event`). Все упоминания `/unisender-event` в этой спеке — исторические.
- **Авторизация:** static X-Auth-Token (не HMAC). Секрет — `settings.unisender_webhook_secret` (используется как bearer-токен).
- **Поля настроек:** `unisender_webhook_header_name` отсутствует. Используется только `reengagement_enabled` и `reengagement_hourly_limit`.
- **Тесты HMAC:** удалены.

См. актуальную реализацию в `backend/api/webhooks.py` и `docs/superpowers/plans/2026-05-25-re-engagement-agent.md` (Task 6).

## Цель

Один автономный агент, который раз в час дожимает молчащих лидов в окне 48-72 часа после первой отправки. Один follow-up на лида, plain-text, голос коллеги. Источник истины для решения «дожимать или нет» — стадия лида и таблица `email_events`. Идемпотентность через `enrichment.reengagement_log`.

## Контекст и причины

После Sprint 11 (link-shortener) воронка выглядит так:
1. Pain-Mapper генерит pitch v9/v10 → UniSender отправляет.
2. Лид открывает письмо → (UniSender ловит событие, но мы его не сохраняем).
3. Лид кликает на `/r/{slug}` → `link_clicks`.
4. Лид заполняет форму на Tilda → стадия `MEETING_REQUESTED`/`BRIEFED`.

Три точки оттока без дожима:
- **Открыл, не кликнул.** Самый ранний сигнал, но мы его не видим без open-tracking.
- **Кликнул, не дошёл до формы.** Видно в `link_clicks`, не было ни одного дожима.
- **Заполнил форму ROI, не появился на встрече.** `stage = MEETING_REQUESTED` 24-72 часа — Sprint 9 backlog риск 1.

Решение из brainstorming 2026-05-25: **единый агент по всем трём сегментам, один короткий шаблон**. Решение «слать или нет» определяется SQL-фильтром на стадиях и наличии bounce/spam-событий. Сегмент (`opened`/`clicked`/`no_event`) — только в телеметрии, не в логике.

## Архитектура

```
┌──────────────────────────────────────┐
│  UniSender Go (внешний)              │
│  события: opened/clicked/bounced/    │
│  delivered/spam_complaint            │
└──────────────┬───────────────────────┘
               │ webhook POST + HMAC
               ▼
┌────────────────────────────────────────────────┐
│  backend/api/webhooks.py                       │
│  ⎯ POST /webhooks/unisender (расширен в Task 6)│
│    - HMAC validation → 403 на mismatch         │
│    - INSERT ON CONFLICT в email_events         │
│    - stage → LOST на hard_bounced/spam_complaint│
│      (только если лид в ранних стадиях)         │
└──────────────┬─────────────────────────────────┘
               │
               ▼
┌─────────────────────────────────┐  ┌──────────────────────────┐
│ email_events (новая)            │  │ outreach_attempts        │
│  PK: event_id (VARCHAR(64))     │  │  + is_reengagement BOOL  │
│  inn, event_type, event_at,     │  │  (partial index)         │
│  payload JSONB                  │  │                          │
└─────────────────────────────────┘  └────────────┬─────────────┘
                                                  │
                              ┌───────────────────┘
                              │ читает
                              ▼
┌──────────────────────────────────────────────────────┐
│  backend/agents/re_engagement/runner.py              │
│  cron: 15 * * * * (раз в час, kill-switch ENV)       │
│                                                      │
│  SELECT кандидатов:                                  │
│    stage IN ('sent','meeting_requested')             │
│    AND last sent_at BETWEEN now()-72h AND now()-48h  │
│    AND NOT (enrichment ? 'reengagement_log')         │
│    AND нет hard_bounced/spam_complaint/unsubscribed  │
│    AND email NOT NULL                                │
│    LIMIT 50                                          │
│                                                      │
│  для каждого:                                        │
│    render_followup(lead) → safe_send_email()         │
│    enrichment.reengagement_log = {...}               │
│    outreach_attempts.is_reengagement = True          │
└──────────────────────────────────────────────────────┘
```

## Компоненты

### Новые файлы
- `backend/agents/re_engagement/__init__.py`
- `backend/agents/re_engagement/runner.py` — cron-entrypoint
- `backend/agents/re_engagement/templates.py` — шаблон + `render_followup` + `_normalize_subject` + `REENGAGEMENT_VERSION`
- `deploy/cron.d/reengage` — cron-задача
- `alembic/versions/XXX_reengagement.py` — миграция (email_events + is_reengagement)
- Тесты: `tests/test_reengage_subject.py`, `tests/test_reengage_template.py`, `tests/test_reengage_classify_trigger.py`, `tests/test_unisender_webhook_parsing.py`, `tests/test_reengage_runner_query.py`, `tests/test_email_events_idempotent.py`, `tests/test_unisender_webhook_endpoint.py`

### Изменённые файлы
- `backend/api/webhooks.py` — расширить существующий `POST /webhooks/unisender` (новый endpoint не создавался; см. Task 6 в плане)
- `backend/db/models.py` — модель `EmailEvent` + поле `OutreachAttempt.is_reengagement`
- `backend/core/settings.py` — `unisender_webhook_secret`, `unisender_webhook_header_name`, `reengagement_enabled`, `reengagement_hourly_limit`
- `backend/services/safe_send.py` (или где сейчас живёт `safe_send_email`) — расширить сигнатуру параметром `is_reengagement: bool = False`, который пробрасывается в `outreach_attempts.is_reengagement`. Существующие вызовы не ломаются (default).

### Не трогаем
- Pain-Mapper, Briefer, SoW-Architect
- HMAC-схему `/webhooks/audit-tilda`
- `safe_send_email` (Sprint 9, идемпотентность уже там)
- `LeadStage` enum — `OPENED`/`CLICKED` НЕ добавляем (вариант B: технические события не меняют бизнес-стадию)

## Данные

### Таблица `email_events` (новая)

```sql
CREATE TABLE email_events (
    event_id            VARCHAR(64)   PRIMARY KEY,
    inn                 VARCHAR(12)   NOT NULL REFERENCES leads(inn) ON DELETE CASCADE,
    provider_message_id VARCHAR(64),
    event_type          VARCHAR(32)   NOT NULL,
    event_at            TIMESTAMPTZ   NOT NULL,
    received_at         TIMESTAMPTZ   NOT NULL DEFAULT now(),
    payload             JSONB         NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT email_events_event_type_check
        CHECK (event_type IN (
            'delivered','opened','clicked','bounced',
            'unsubscribed','spam_complaint','soft_bounced','hard_bounced'
        ))
);

CREATE INDEX ix_email_events_inn_event_at  ON email_events (inn, event_at DESC);
CREATE INDEX ix_email_events_type_at       ON email_events (event_type, event_at DESC);
```

**Решения по типам:**
- `event_id PRIMARY KEY` → идемпотентность через `INSERT ON CONFLICT DO NOTHING`.
- `inn VARCHAR(12)` (не INT) — у ИП 12 цифр, у юрлиц 10, нельзя терять ведущие нули.
- `TIMESTAMPTZ` обязательно — иначе implicit-конверсии при сравнении с `now() AT TIME ZONE 'UTC'`.
- `payload JSONB` — расширяемо без миграций (`spam_complaint_source`, `click_url`, `user_agent`).
- `CHECK` вместо PG ENUM — добавление нового типа события не блокирует миграцию (PG ENUM ALTER требует commit, не работает внутри транзакции миграции).

### Изменение `outreach_attempts`

```sql
ALTER TABLE outreach_attempts ADD COLUMN is_reengagement BOOLEAN NOT NULL DEFAULT FALSE;
CREATE INDEX ix_outreach_attempts_lead_reengagement
    ON outreach_attempts (lead_inn, is_reengagement)
    WHERE is_reengagement = TRUE;
```

Partial-индекс маленький, покрывает запрос «был ли дожим у этого лида».

### Изменение `leads.enrichment` (без миграции, JSONB)

```json
{
  "reengagement_log": {
    "sent_at": "2026-05-27T08:30:15+00:00",
    "version": "v1",
    "provider_message_id": "abc123",
    "trigger_event": "opened"
  }
}
```

`trigger_event` ∈ `{opened, clicked, no_event}` — телеметрия, не логика.

## Поток данных

### Сценарий 1 — UniSender прислал событие

```
POST /webhooks/unisender    (исторически в спеке планировался /unisender-event с HMAC;
                             фактически реализация в Task 6 — расширение Sprint 4 endpoint'а
                             с X-Auth-Token. Блок ниже описывает изначальный замысел с HMAC.)
Headers: X-Sender-Signature: <hmac_sha256(body, UNISENDER_WEBHOOK_SECRET)>
  ВАЖНО: точное имя header'а уточнить при настройке webhook'а в админке
  UniSender Go (может быть X-Signature / Authorization / другое). Имя
  закрепляется в settings.unisender_webhook_header_name перед первым
  prod-деплоем. До этого тесты пишутся под X-Sender-Signature.
Body (UniSender Go формат):
  {
    "events_by_user": [{
      "user_id": <int>,
      "events": [
        {
          "event_id": "uns_evt_abc123",
          "event_name": "opened",
          "event_data": {
            "metadata": { "inn": "5904370029" },
            "job_id": "job_xyz",
            "email": "prm@asoik.com",
            "delivery_info": {
              "delivery_subevent_timestamp": 1717012345,
              "user_agent": "Mozilla/5.0 ...",
              "url": "https://aidigitalservice.ru/r/abc"
            }
          }
        }
      ]
    }]
  }
```

**Обработка:**
1. `hmac.compare_digest(hmac_sha256(body, secret), header)` → mismatch = **403 без тела**, лог `warning`.
2. Для каждого события:
   - Нет `metadata.inn` → лог `warning "orphan event"`, **пропуск, не 4xx**.
   - `INSERT INTO email_events ... ON CONFLICT (event_id) DO NOTHING`.
   - `event_name IN ('hard_bounced', 'spam_complaint')` И `lead.stage IN ('sent','discovered','pitched')` → `UPDATE leads SET stage = 'lost', enrichment = enrichment || '{"bounce_reason": ...}'`. Для лидов в более поздних стадиях стадию НЕ меняем.
3. Всегда `200 OK` (даже если все события дубли) — иначе UniSender ретраит.
4. На любую parsing-ошибку — лог `error`, `200 OK` (чтобы UniSender не зацикливался).

### Сценарий 2 — Cron поднимает агента

```
15 * * * *  python -m backend.agents.re_engagement.runner

runner.py:
  if not settings.reengagement_enabled: log+exit
  with Session() as db:
    candidates = SELECT ... LIMIT settings.reengagement_hourly_limit
  for lead in candidates:
    trigger = _classify_trigger(email_events_for_lead)  # opened|clicked|no_event
    subject, body = render_followup(lead, original_subject_from_last_attempt)
    result = safe_send_email(lead, subject, body, is_reengagement=True)
    if result.sent:
      UPDATE leads SET enrichment = jsonb_set(...) WHERE inn = ...
      db.commit()
    else:
      log+continue
  touch /tmp/reengage_alive
```

**SQL-фильтр кандидатов:**

```sql
SELECT l.*
FROM leads l
JOIN LATERAL (
    SELECT sent_at
    FROM outreach_attempts
    WHERE lead_inn = l.inn AND status = 'sent' AND is_reengagement = FALSE
    ORDER BY sent_at DESC
    LIMIT 1
) last_oa ON TRUE
LEFT JOIN email_events ee_dead ON ee_dead.inn = l.inn
    AND ee_dead.event_type IN ('hard_bounced','spam_complaint','unsubscribed')
WHERE l.stage IN ('sent', 'meeting_requested')
  AND last_oa.sent_at BETWEEN now() - interval '72 hours' AND now() - interval '48 hours'
  AND NOT (l.enrichment ? 'reengagement_log')
  AND ee_dead.event_id IS NULL
  AND l.email IS NOT NULL
ORDER BY last_oa.sent_at ASC
LIMIT 50;
```

**Окно 48-72ч (не `< 48h`):** при cron'е раз в час лид с `sent_at = 50h` попадёт. Без верхней границы лид с `sent_at = 30 дней` тоже попадёт (если cron не работал) и получит дожим — это спам. Что выпало из окна — забыли, отбиваемся через housekeeping (отдельный спринт).

### `_classify_trigger` (чистая функция)

```python
def _classify_trigger(events: list[EmailEvent]) -> Literal['opened', 'clicked', 'no_event']:
    """Приоритет: clicked > opened > no_event. Только для телеметрии."""
```

## Шаблон follow-up'а

### Принципы (что НЕ делаем)

- НЕ повторяем pain-block первого письма.
- НЕ пересылаем ссылку повторно (это второй pitch, не follow-up).
- НЕ упоминаем нишу/специфику — было в pitch.
- НЕ вставляем подпись с регалиями.
- НЕ используем CTA-глагол («посмотрите», «откройте», «заполните»). CTA в follow-up'е — разрешение молчать.
- Никаких эмодзи. Никаких «Sent from…». Никаких PS-ссылок.

### Шаблон v1

```
Тема: Re: {{ normalized_original_subject }}

{{ greeting }}

Пишу уточнить — удалось посмотреть расчёт?

Если тема сейчас не актуальна, просто ответьте «не сейчас» — я больше не буду беспокоить. Если интересно, но не было времени, я подожду.

Михаил
```

Где:
- `greeting`: есть `fio_director` → `«{Имя Отчество}, добрый день.»` (формат [[pitch-greeting]]); иначе → `«Добрый день.»`.
- `Михаил` без точки, без «Горбунов», без регалий.

### `_normalize_subject` (защита от Re: Re: Re:)

```python
import re

RE_PREFIX_PATTERN = re.compile(r'^(?:\s*re\s*:\s*)+', re.IGNORECASE)

def _normalize_subject(original: str) -> str:
    stripped = RE_PREFIX_PATTERN.sub('', original)
    return f"Re: {stripped}"
```

Покрывает: `X` → `Re: X`, `Re: X` → `Re: X`, `RE:RE: X` → `Re: X`, `re : X` → `Re: X`.

### Контракт `render_followup`

```python
REENGAGEMENT_VERSION = "v1"

def render_followup(lead: Lead, original_subject: str) -> tuple[str, str]:
    """Returns (subject, body) — оба plain-text."""
```

Шаблон — f-string в `templates.py`. Не Jinja2.

## Безопасность

- `UNISENDER_WEBHOOK_SECRET` — в `.env` (`/etc/ai-sdr/.env` на VPS). Не коммитим.
- 403 при mismatch — **без тела** (никаких подсказок атакующему).
- Никаких secret'ов или HMAC-значений в логах. Лог только факт mismatch.
- Rate limit не делаем (UniSender — единственный отправитель). Опционально — IP-whitelist в nginx отдельным коммитом.

## Наблюдаемость

### Логи (`loguru`)

```python
# webhook
logger.info("unisender_webhook: inn={} event={} event_id={}", inn, event_name, event_id)
logger.warning("unisender_webhook: HMAC mismatch from {}", request.client.host)  # → 403
logger.warning("unisender_webhook: orphan event (no metadata.inn) event_id={}", event_id)
logger.error("unisender_webhook: parsing error: {!r}", exc)  # → 200

# runner
logger.info("reengage: запуск, кандидатов={}", len(candidates))
logger.info("reengage: лид={} trigger={} → отправлено", lead.inn, trigger)
logger.warning("reengage: лид={} → пропуск, причина={}", lead.inn, reason)
logger.info("reengage: завершён, sent={} skipped={}", sent_count, skipped_count)
```

### Heartbeat

`/tmp/reengage_alive` обновляется при успешном завершении. Аналог `imap_listener`.

### Метрики (SQL)

```sql
-- Сколько дожимов за неделю
SELECT COUNT(*) FROM outreach_attempts
WHERE is_reengagement = TRUE AND sent_at > now() - interval '7 days';

-- Воронка opened → reengaged → replied
SELECT
  COUNT(DISTINCT ee.inn) FILTER (WHERE ee.event_type = 'opened') AS opened,
  COUNT(DISTINCT oa.lead_inn) FILTER (WHERE oa.is_reengagement) AS reengaged,
  COUNT(DISTINCT l.inn) FILTER (
    WHERE l.stage IN ('replied_warm','replied_hot') AND l.enrichment ? 'reengagement_log'
  ) AS replied_after_reengage
FROM leads l
LEFT JOIN email_events ee ON ee.inn = l.inn AND ee.event_at > now() - interval '14 days'
LEFT JOIN outreach_attempts oa ON oa.lead_inn = l.inn AND oa.sent_at > now() - interval '14 days';
```

Endpoint `GET /admin/reengage-stats` — опционально, решим после первой недели.

## Тесты (TDD)

### Уровень 1 — pure functions

- `tests/test_reengage_subject.py` — `_normalize_subject`: `X`, `Re: X`, `RE: X`, `Re: Re: X`, `re : X`, `""`, кириллица.
- `tests/test_reengage_template.py` — `render_followup`: с ФИО / без / уже-Re-в-subject.
- `tests/test_reengage_classify_trigger.py` — приоритет clicked > opened > no_event.
- `tests/test_unisender_webhook_parsing.py` — валидный батч, orphan, soft/hard_bounced.

### Уровень 2 — БД (SQLite fixture)

- `tests/test_reengage_runner_query.py`:
  - `sent` + 50h назад → попал
  - `sent` + 30h назад → НЕ попал
  - `sent` + 80h назад → НЕ попал
  - есть hard_bounced → НЕ попал
  - есть reengagement_log → НЕ попал
  - `replied_hot` → НЕ попал
  - `meeting_requested` + 60h → попал (Sprint 9 backlog риск 1)
- `tests/test_email_events_idempotent.py` — два одинаковых `event_id` → одна запись.

### Уровень 3 — HMAC + endpoint

- `tests/test_unisender_webhook_endpoint.py` (TestClient):
  - валидный HMAC → 200, запись есть
  - невалидный HMAC → 403, без тела, ничего не записано
  - `hard_bounced` в стадии `sent` → стадия `lost`
  - `hard_bounced` в стадии `replied_hot` → стадия НЕ меняется

**TDD-порядок:** юниты → БД-фильтр → endpoint. Каждый коммит — один зелёный тест.

## Конфигурация (`.env`)

```bash
UNISENDER_WEBHOOK_SECRET=<32-byte hex>
UNISENDER_WEBHOOK_HEADER_NAME=X-Sender-Signature   # уточнить в админке UniSender
REENGAGEMENT_ENABLED=false                          # kill-switch, по умолчанию OFF
REENGAGEMENT_HOURLY_LIMIT=50
```

`REENGAGEMENT_ENABLED=false` для первого деплоя — страховка: миграция и webhook идут отдельно от включения cron'а.

## Roll-out план

1. **Локально:** миграция + endpoint + тесты → зелёный пайплайн.
2. **Прод (VPS):** alembic upgrade, деплой кода, `REENGAGEMENT_ENABLED=false`.
3. **UniSender admin:** включить трекинг открытий + подписать webhook на `https://api.aidigitalservice.ru/webhooks/unisender` (без `-event` — этот endpoint существует с Sprint 4, в Sprint 12 расширен записью в email_events).
4. **Smoke-test:** послать тестовое письмо самому себе через существующий `send_one`, открыть, кликнуть → проверить 3 записи в `email_events`.
5. **Включить cron:** `REENGAGEMENT_ENABLED=true`, первый запуск с `--dry-run` (печать SQL-кандидатов без отправки), затем без флага.
6. **Мониторинг:** первые 24ч ручной SELECT по `outreach_attempts WHERE is_reengagement`, лог `reengage:` + heartbeat.

## Восстановление после сбоев

- Cron упал в середине обработки 50 кандидатов → следующий запуск через час подберёт остаток (благодаря идемпотентности `outreach_attempts` + `enrichment.reengagement_log`).
- UniSender API недоступен → `safe_send_email` записывает retry-статус, лид НЕ помечается `reengagement_log` → попадёт в следующий тик.
- Webhook вернул 500 → UniSender ретраит, благодаря `ON CONFLICT (event_id) DO NOTHING` дублей не будет.
- Накопилось 300 лидов после простоя → cron обработает их за 6 часов (50/час), без перегрузки UniSender.

## Связанные документы и memory

- [[sprint9-backlog]] — риск 1 «дыра после ROI», прародитель этой задачи
- [[idempotent-send-pattern]] — урок из ASOIK triple-send, лежит в основе `safe_send_email`
- [[link-shortener-voice]] — plain-text only, никаких HTML-кнопок
- [[pitch-v9-living-voice]] — голос коллеги
- [[pitch-greeting]] — формат «Имя Отчество, добрый день.»
- [[lead-data-layout]] — где что лежит в leads (features / enrichment / столбцы)
- `docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md`
