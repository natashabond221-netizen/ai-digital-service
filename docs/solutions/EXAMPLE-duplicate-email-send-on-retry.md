---
title: Дублирующая отправка письма при retry send-скрипта
problem_type: bug
component: outreach
severity: high
tags: [unisender, idempotency, retry, sqlalchemy, postgresql, outreach]
date_solved: 2026-05-20
related_commits: []
---
# Дублирующая отправка письма при retry send-скрипта

## Симптом

Получатель (pilot `prm@asoik.com`) получил **3 одинаковых письма за ~10 секунд**:

- job_id `1wPc6y-000mCR-CG1b` — 08:17:04 UTC
- job_id `1wPc72-000mOp-4npW` — 08:17:08 UTC
- job_id `1wPc77-000m0k-9Q8H` — 08:17:13 UTC

## Корневая причина

Send-скрипт выполнял две операции подряд, **не атомарно**:

1. `await EmailUnisenderChannel.send(...)` → письмо ушло, job_id выдан (успех).
2. `UPDATE leads SET stage='sent', outreach_log=...` → **падал на SyntaxError**: в SQLAlchemy `text()` использовался PostgreSQL-cast `:entry::jsonb` — двойное `::` после bind-параметра конфликтует с парсером SQLAlchemy.

Скрипт вылетал с ненулевым кодом. А обёртка `for i in 1 2 3; do ssh ... && break; done` трактовала это как сетевую ошибку и **перезапускала скрипт**. Каждый прогон: письмо отправлялось заново + UPDATE снова падал. Итог — 3 письма, 0 успешных UPDATE.

## Решение

1. Hotfix-скрипт на psycopg2 напрямую (без SQLAlchemy `text()` — обошли `::jsonb`-конфликт): выставил `stage='sent'`, `last_outreach_at=NOW()`, записал 3 job_id в `outreach_log` с пометкой инцидента.
2. После этого `last_outreach_at IS NOT NULL` → следующий прогон с pre-flight проверкой не отправит повторно.

## Как не повторить (правила на будущее)

1. **БД-флаг ПЕРВЫМ, потом send, потом патч статуса.** Запись `pending` со свежим UUID `tx_id` до вызова `send()`. Реализовано в таблице `outreach_attempts` + сервис `safe_send_email`.
2. **Pre-flight check** в send-скрипте: до `channel.send()` проверять `last_outreach_at < NOW() - interval '5 minutes'` и `stage NOT IN ('sent', ...)`. Иначе `raise SystemExit`.
3. **Не оборачивать send в shell retry-loop.** SSH-retry допустим только для read-only (`docker ps`, `select`). Для write — один проход, fail быстро.
4. **SQL hygiene:** не использовать `::type` cast после bind-параметра в SQLAlchemy `text()`. Альтернативы: psycopg2 напрямую, ORM-маппинг, или `to_jsonb()` на стороне SQL.

## Проверка применимости

При любой новой последовательности «внешний side-effect → обновление БД» свериться с этим документом: операция устойчива к повтору? Если нет — применить паттерн `outreach_attempts` + `safe_send_email`.
