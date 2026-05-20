# Sprint 9: Outreach Safety — Idempotent Send Pattern

## Кому это

Если ты пишешь любой ad-hoc send-скрипт (одноразовая отправка лиду или
батч на N компаний) — прочитай этот файл перед тем как тащить код в прод.

## Почему

2026-05-20, pilot АСОИК получил 3 копии одного и того же письма за 10
секунд из-за SQL-ошибки внутри SSH retry-loop. Подробности —
`.claude/projects/*/memory/project_asoik_triple_send_incident_20260520.md`.

После этого инцидента введён обязательный pattern для всех ad-hoc-отправок.

## Правило

ВСЕ send-скрипты ходят через `backend.services.outreach_sender.safe_send_email`.

Никакого прямого вызова `EmailUnisenderChannel().send()` в ad-hoc-скриптах.
Никакого ручного UPDATE leads SET stage='sent' без проверки
outreach_attempts.

## Шаблон

См. `scripts/send_pilot.py`. Скопируй, поменяй args, не трогай логику
вокруг safe_send_email.

## Формат tx_id

`f"{lead_inn}:{template_version}:{batch_id}"`

- `lead_inn` — ИНН лида, 10-12 цифр
- `template_version` — `v9.4` (или какая версия Pain-Mapper)
- `batch_id` — короткий слаг батча: `pilot`, `perm-20260520`, `moscow-pack-1`

Пример: `5904370029:v9.4:pilot-asoik-original`

## ЗАПРЕТЫ

1. НЕ запускать send-скрипты через `for i in 1 2 3; do ssh ... && break; done`.
   Один проход. Упало — читать логи, не повторять автоматически.
2. НЕ менять stage/last_outreach_at до того как safe_send_email вернул
   status='sent'. Иначе при ошибке UniSender лид окажется «отправленным»
   фактически без письма.
3. НЕ копировать pattern из /tmp/send_pilot_asoik.py (он удалён, был
   тот самый сломанный скрипт инцидента). Используй scripts/send_pilot.py.

## Smoke-test после деплоя

После того как миграция выкатана (`make -f deploy/Makefile deploy`):

```bash
# Шаг 1: Запустить send-скрипт для АСОИК (должен ничего не отправить,
# потому что есть backfill-запись со status='sent').
ssh aidigitalservice-aisdr 'docker exec ai-sdr-backend python /app/scripts/send_pilot.py 5904370029 --batch-id pilot-asoik-original'
# Ожидаем: status=sent, job_id=1wPc6y-000mCR-CG1b, БЕЗ API-вызова.

# Шаг 2: Запустить для тестового адреса (если есть тестовый лид).
# Ожидаем: одна попытка, UniSender принимает (status=sent), новая
# запись в outreach_attempts.
```

## См. также

- `docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md` — design spec
- `docs/superpowers/plans/2026-05-20-idempotent-send-pattern.md` — implementation plan
- `.claude/projects/*/memory/feedback_idempotent_send_pattern.md` — общее правило
