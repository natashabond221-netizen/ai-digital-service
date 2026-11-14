# План: ассистент, этап 1 (малый) — исполнитель очереди + утренний отчёт

Спека: `docs/superpowers/specs/2026-11-13-assistant-design.md` (утверждена 14.11, §3, §3а, §10).

Готово, когда: «1+А» в Telegram → без Михаила ≤15 мин письмо в карточке и «✍️ Письмо готово»;
очередь Hunter разбирается сама в пределах дневного лимита; в 08:00 МСК отчёт; проверки
изоляции пройдены; тесты зелёные.

## Устройство
- Работу не ставим в очередь отдельными хуками — исполнитель **сам спрашивает следующую**:
  `POST /runner/jobs/claim` выбирает по статусам разборов: сначала `chosen` (письмо),
  потом `queued` с сайтом (разбор, не больше `KP_RUNNER_DAILY_LIMIT` в сутки МСК).
  Каждый запуск — строка `assistant_jobs` (журнал + защита от двойной работы).
- Зависшая задача (> `KP_RUNNER_JOB_TIMEOUT_MIN`) считается упавшей; после 2 падений
  разбор исполнитель больше не берёт (ждёт Михаила).
- `/runner/*` — только Bearer `KP_RUNNER_TOKEN` (Depends). Там лишь: claim, finish,
  создать/обновить разбор, положить письма. Отправки, Hunter, мессенджера нет.
- Исполнитель — `scripts/kp_runner.py` (только stdlib) под пользователем `kp-runner`,
  `claude -p --model sonnet --permission-mode dontAsk --allowedTools …`, рабочая папка
  `/srv/kp-runner/work` с копией скилла.

## Задачи
1. `AssistantJob` + миграция `20261114_1200` → verify: тест модели; up→down→up на PG (если есть).
2. Настройки `kp_runner_token`, `kp_runner_daily_limit=5`, `kp_runner_job_timeout_min=60`,
   `assistant_report_enabled=False` → verify: тесты runner.
3. `backend/api/runner.py`: auth, claim, finish, upsert, letters → verify: тесты — без/с чужим
   токеном 401, токен не задан 503; claim: chosen раньше queued, лимит, таймаут, 2 падения;
   список маршрутов `/runner` ровно ожидаемый (нет send/hunter).
4. Уведомления: письмо готово; падение — одно сообщение, без повторов той же причины → тесты.
5. Утренний отчёт: `build_morning_report(db, day)` + цикл 08:00 МСК за флагом → тесты.
6. `push_prospect.py`: режим токена (`KP_RUNNER_TOKEN` → `/runner/prospects`, Bearer) → тест.
7. `scripts/kp_runner.py`: claim → prompt → claude → finish; лимит подписки → пауза → тесты с
   подменой запуска.
8. `deploy/kp-runner/`: `setup.sh` (sudo, Михаил), `kp-runner.service`, `settings.json`
   (разрешения Claude), `CHECK.md` (проверки изоляции и ловушка) → verify: `bash -n`, json валиден.
