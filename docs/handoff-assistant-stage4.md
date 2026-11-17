# Передача: ассистент Михаила, этап 4

Для нового агента Claude Code. Прочитай целиком, потом `CLAUDE.md`, `CLAUDE.local.md`,
`docs/agent-board.md` и память (`MEMORY.md`, особенно `assistant-spec-2026-11-13.md` и
`assistant-prod-down-2026-11-16.md`). Общение с Михаилом — на русском, коротко, без жаргона.

## Задача
Этап 4 спеки `docs/superpowers/specs/2026-11-13-assistant-design.md` (§6 «Экраны», §10, §12):
1. **Вкладка «🤖 Ассистент» в панели** (Streamlit, `frontend/streamlit_app.py`, вкладки в
   `st.tabs(...)` около стр. 1779): лента задач `assistant_tasks` (статус, цена) → раскрыть =
   шаги `assistant_steps` (Input → Reasoning → Tool → Output); блок «Ждут подтверждения» с
   кнопками «Утверждаю / Отмена» (те же `graph.approve/cancel`); расходы за день и месяц
   (`cost_usd` задач и `assistant_jobs`, Apify). Нужны ручки чтения в бэкенде (под тем же входом
   панели, что `/leads/...`).
2. **Ответы голосом** (опция, по умолчанию текст): ответ помощника озвучивается ElevenLabs
   (`backend/services/elevenlabs_client.py` уже есть; по памяти ElevenLabs — только голос) и
   уходит в Telegram `sendVoice` (OGG/Opus — конвертация ffmpeg). Включение — командой боту
   («отвечай голосом / текстом») или настройкой. Платный вызов: потолок символов в сутки.
3. **Недельная воронка** — по понедельникам в 09:00 МСК в Telegram: найдено → разобрано → выбрано
   → письмо → отправлено → открыли → ответили, неделя к неделе. Цикл как `report_loop`
   (`backend/services/morning_report.py`), под замком `lock_for`.
4. **Звонки** (§12): утренний список «кому позвонить» (карточки без почты или открыли и молчат) +
   короткий скрипт; итог звонка голосом/текстом → в карточку + напоминание. Голосовой обзвонщик
   запрещён законом (память `voice-agent-legal-block`) — звонит только Михаил.

Порядок по правилу проекта: сначала схема (state / таблицы), потом инструменты (MCP), потом код.
План — в `docs/superpowers/plans/`, список шагов — в `TASKS.md` своей копии ветки. Перед кодом
согласуй с Михаилом объём (возможно, не всё сразу) и цену голоса.

## Что уже есть (17.11.2026, main c246271, прод = 2248ad3 + изменения только исполнителя)
- **Помощник в Telegram** (бот Студии, чат `alerts_telegram_chat_id`, флаг `ASSISTANT_ENABLED=true`):
  голос → Whisper ProxyAPI → граф `backend/agents/assistant/` (understand Haiku через нативный
  ProxyAPI → plan кодом → gate → execute через MCP `backend/mcp/aids_panel.py` → report_out /
  answer). Намерения: find_companies (платно, только после «✅ Утверждаю»), research, report,
  queue, question (свободный ответ по `data_snapshot`), niche_research. Журнал — `assistant_tasks`,
  `assistant_steps`.
- **Исполнитель** на VPS vibe: пользователь `kp-runner`, `scripts/kp_runner.py`, Claude по подписке
  Михаила без терминала (`--restricted`), виды: letters, research, followup, niches. Обновление —
  Михаил: `sudo bash …/deploy/kp-runner/setup.sh && sudo systemctl restart kp-runner`.
- **Дожим** (`backend/services/followup.py`, в 08:00 с утренним отчётом), **биржи**
  (`backend/services/exchange_watch.py`, флаг `EXCHANGE_WATCH_ENABLED=true`; старый `~/fl-watch`
  выключен 17.11), **проверка текста** и **разбора по шаблону** (`backend/services/letter_check.py`),
  **проверка сайта кодом** (`.claude/skills/b2b-kp/scripts/site_check.py`), **расклад дня**
  (`scripts/day_report.py`, запуск в контейнере backend на проде).

## Грабли (каждая уже стоила времени)
- **Прод лёг 16.11 на час**: стартовая функция за флагом без `import asyncio` (в `backend/main.py`
  импорты локальные). Любой новый `@app.on_event("startup")` за флагом — тест с флагом = true.
- **Модели**: OpenRouter с прода — 403; Google/Anthropic через OpenRouter-маршрут ProxyAPI — тоже 403.
  Только нативные маршруты ProxyAPI (`anthropic-native/...`, `/openai/v1/...`), ключ OPENROUTER_API_KEY.
- **Прод**: тебе доступны только `ssh prod-aisdr make -C app -f deploy/Makefile
  <deploy|migrate|backup|backup-list|health|ps|alembic-current>`. Логи, `.env`, nginx — руками
  Михаила в веб-консоли (вставка там иногда задваивает команду). `.env` не читать.
- **Порядок выката**: «да» Михаила → merge в main (отдельная копия `git worktree add --detach`) →
  push → backup → deploy → health → сверить SHA. Merge, push, деплой, платные вызовы — стоп-точки.
- **Тесты**: полный `pytest` на VPS молча обрывается по памяти — гонять двумя половинами (до и
  после `tests/test_image_validation.py`), сам файл отдельно. Без `tests/test_reengage_run_once.py`
  (2 старых падения).
- **Ветки**: работай в своей копии `.worktrees/<задача>` от main. На Маке main сейчас занят другим
  агентом (чистка веток) — Мак синхронизируй только `git fetch origin`, рабочие файлы не трогай.
- **Исполнитель**: модели нельзя давать файлы вместе с вебом (утечка через адрес WebFetch);
  запрет Read в Claude Code закрывает и Write. Ловушки — `deploy/kp-runner/CHECK.md`.
- **Streamlit**: проверяй экраны `streamlit.testing.v1.AppTest` с подменой `_api_get/_api_post`
  (выдёргивай функцию через `ast`) — живого прогона панели у тебя нет.

## Открыто у Михаила (не твоя задача, но знай)
13 разборов ждут выбора зацепок, 2 карточки — отправка в мессенджер, лимит писем 10 в день.
