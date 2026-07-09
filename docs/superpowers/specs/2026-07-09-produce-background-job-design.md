# Надёжный фоновый produce (ДЕФЕКТ 0 контент-фабрики)

**Дата:** 2026-07-09
**Ветка:** `feat/produce-background-job` (от `feat/studio-subdomain`)
**Статус:** дизайн утверждён, готов к плану

## Проблема

Эндпоинт `POST /screenwriter/scripts/{id}/produce` ([backend/api/screenwriter.py:172](../../../backend/api/screenwriter.py#L172))
синхронно `await`-ит `director_run` + `generator_run_full` — это 15-25 минут внутри
одного HTTP-запроса. Последствия, вскрытые на первом e2e-прогоне (storyboard `2bf042b3`,
2026-07-09):

1. **Панель рвёт по таймауту.** `screenwriter_app.py` ждёт ответ в `st.spinner`
   ([frontend/screenwriter_app.py:151](../../../frontend/screenwriter_app.py#L151)); связь обрывается раньше финала.
2. **Задача живёт только в памяти воркера.** При рестарте backend зависший produce
   умирает бесследно — нет наблюдаемости, нет способа узнать «что произошло». Ровно
   этот инцидент разбирали в конце сессии 2026-07-09 (`restart backend` через веб-консоль).
3. **Сцены падают по коротким таймаутам.** Логи: `ref_frame not ready in 60s`,
   `veo timeout 300s`. Часть сцен (нечётные) не сгенерилась, mp4 не собрался.

**Замечание по «veo→fast»:** veo УЖЕ использует `veo3_fast`
([media_clients.py:25](../../../backend/agents/content/factory/media_clients.py#L25)). Смена модели не нужна —
проблема в таймауте `VIDEO_MAX_WAIT=300`, а не в модели.

## Границы захода

**Делаем:** только ДЕФЕКТ 0 — довести produce до надёжного mp4 с наблюдаемостью.

**НЕ делаем (следующие спринты):**
- Качество роликов — этничность (Д1), каст голосов (Д2/Д3). См.
  [[project_factory_quality_defects_20260709]]. Смысл появится, только когда линия
  доходит до конца и ролик можно посмотреть.
- Встроенный видео-плеер в панели (сейчас — путь к файлу).
- Косметика панели (русские подписи режимов, широкие поля логлайна).

## Архитектура

Копируем проверенный паттерн **Hunter-job** ([backend/db/models.py:508](../../../backend/db/models.py#L508)
`HunterJob` + `/hunter/jobs`). Никакой новой инфраструктуры (без Redis/Celery) —
для однопользовательской системы это правильный вес. Всё в текущем backend.

```
Панель → POST /produce → 202 {job_id}   (мгновенно; work уходит в BackgroundTasks)
                              │
                              ▼
                    produce_jobs (running) ──Bg──> director_run → generator_run_full
                              │ heartbeat (last_seen_at)          │
Панель → [Обновить] → GET /jobs/{id} ← status/stats/path ◄────────┘ done | done_partial | failed
```

### Часть 1 — таблица `produce_jobs`

Зеркалит `HunterJob`. Миграция `20260709_XXXX_produce_jobs`,
`down_revision = "20260708_1200"` (текущий head).

| Поле | Тип | Назначение |
|---|---|---|
| `id` | UUID PK (default uuid4) | = job_id, отдаётся панели |
| `status` | String(16), index | `running` / `done` / `done_partial` / `failed` |
| `script_id` | UUID, FK `content_scripts.id` ondelete SET NULL | какой сценарий продюсим |
| `stats` | JSONB, default dict | `{scenes_total, scenes_ok, scenes_failed:[idx], storyboard_id}` |
| `started_at` | timestamptz, server_default now | старт |
| `last_seen_at` | timestamptz, server_default now | heartbeat для sanation |
| `finished_at` | timestamptz, nullable | финал |
| `error_msg` | String(512), nullable | фатал (нет раскадровки и т.п.) |
| `final_video_path` | String, nullable | путь к mp4 при done/done_partial |

CheckConstraint на `status` (как у HunterJob).

### Часть 2 — эндпоинты

Новый роутер-модуль produce-job'ов рядом с `api/screenwriter.py` (или внутри него —
решается в плане; логику работы держим в отдельном модуле `agents/content/factory/produce_job.py`,
чтобы эндпоинт остался тонким).

- **`POST /screenwriter/scripts/{id}/produce`** — меняем поведение: создаёт
  `produce_jobs` row (running), ставит работу в `BackgroundTasks`, возвращает
  `202 {job_id}`. Больше НЕ ждёт результат. Guard: если для этого script уже есть
  `running`-job — возвращаем его job_id (идемпотентность, как у Hunter «уже идёт запуск»).
- **`GET /screenwriter/produce-jobs/{job_id}`** — читает row, отдаёт
  `{status, stats, final_video_path, error_msg, started_at, finished_at}`.

**Функция-работник** (`run_produce_job(job_id)`), запускаемая из BackgroundTasks:
1. читает job → script;
2. `director_run` → storyboard_id (фатал если None → status=failed, error_msg);
3. storyboard draft → approved;
4. `generator_run_full` → gstate;
5. heartbeat `last_seen_at` в узловых точках (минимально: после director, после generator —
   достаточно для sanation-порога 2 мин? НЕТ — генерация одной сцены дольше. Порог для
   produce поднять до разумного, см. Часть 4);
6. подсчёт итога из `gstate` (сколько сцен ok / failed → см. Часть 3);
7. проставить `status` (done / done_partial / failed), `final_video_path`,
   `stats`, `finished_at`.

Вся функция в `try/except` — любой неожиданный сбой → status=failed + error_msg
(система не падает, по правилу проекта).

### Часть 3 — честный итог (partial)

Линия B2 УЖЕ graceful: `generate_*`-узлы при сбое сцены пишут `path=None` + `errors+`
и идут дальше ([media_nodes.py](../../../backend/agents/content/factory/media_nodes.py)), assembler собирает mp4 из
удавшихся. Мы НЕ меняем линию — только честно отражаем её результат в job:

- `scenes_total` = число сцен в раскадровке;
- `scenes_ok` = число сцен с непустым path в `gstate.scene_videos`;
- `scenes_failed` = список индексов с `status=="failed"` / `path is None`;
- итог: `done` если всё ok; `done_partial` если mp4 собран, но есть павшие; `failed`
  если mp4 не собрался вовсе (`final_video_path` пуст).

Лучше ролик с дыркой + честный список, чем ничего.

### Часть 4 — надёжность таймаутов + автоуборка

**Таймауты (media_config.py).** Поднять и вынести в `os.environ` (крутить на VPS без
пересборки образа — прошлый раз обожглись на старом образе панели):

| Константа | Было | Станет (default) | env-переменная |
|---|---|---|---|
| `REF_MAX_WAIT` | 60 | 180 | `FACTORY_REF_MAX_WAIT` |
| `FRAME_MAX_WAIT` | 90 | 180 | `FACTORY_FRAME_MAX_WAIT` |
| `VIDEO_MAX_WAIT` | 300 | 600 | `FACTORY_VIDEO_MAX_WAIT` |

Читаем через `int(os.environ.get(NAME, default))`. poll-интервалы не трогаем.
Теперь produce фоновый — длинный поллинг никого не рвёт.

**Автоуборка зависших (sanation).** Как у Hunter: на старте FastAPI помечаем
`running`-produce-job'ы, у которых `last_seen_at` старше порога, как `failed`
(`error_msg="сервер перезапущен, задача не пережила рестарт"`). Порог для produce
больше hunter-овских 2 мин (одна veo-сцена до 10 мин) — берём с запасом, напр.
`max(VIDEO_MAX_WAIT * 2, 20 мин)`. Это снимает необходимость лезть в веб-консоль и
делать `restart backend`, чтобы добить зависшую задачу.

Heartbeat `last_seen_at` обновляется работником в узловых точках (после director,
перед/после каждой тяжёлой стадии генератора — чтобы sanation не убил живую задачу).

### Часть 5 — панель studio (тонкий UI)

По [[feedback_thin_ui]] — вся логика в API, панель только рендерит.
`frontend/screenwriter_app.py`, кнопка «🚀 Запустить производство»
([screenwriter_app.py:151](../../../frontend/screenwriter_app.py#L151)):

- по нажатию: `POST .../produce` → получаем `job_id`, кладём в `st.session_state`,
  показываем «▶️ Задача запущена: `{job_id[:8]}`. Работаю в фоне.» Спиннер-ожидание
  на 20 мин УБИРАЕМ.
- кнопка «🔄 Обновить статус» → `GET .../produce-jobs/{job_id}` → рендер по статусу:
  - `running` → «⏳ Ещё идёт…»
  - `done` → «✅ Готово. Сцен {ok} из {total}. Файл: `{path}`»
  - `done_partial` → «⚠️ Готово частично. Сцен {ok} из {total} (не вышли: {failed}). Файл: `{path}`»
  - `failed` → «❌ Упало: {error_msg}»

`PRODUCE_TIMEOUT_S` в панели больше не нужен для ожидания (POST теперь мгновенный) —
оставить только короткий таймаут на сам HTTP-вызов.

## Критерии успеха

1. `POST /produce` возвращает `202 {job_id}` за <2 сек (не ждёт генерацию).
2. `GET /produce-jobs/{id}` отдаёт актуальный статус во время и после работы.
3. Зависшая (running >порог) задача авто-метится `failed` при старте backend —
   проверяемо: создать running-row с древним `last_seen_at`, рестарт, статус=failed.
4. При частичном сбое сцен mp4 собирается, job=`done_partial` со списком павших сцен.
5. Таймауты читаются из env — проверяемо: выставить `FACTORY_VIDEO_MAX_WAIT`, увидеть
   в поведении/логах.
6. Панель: запуск не висит; «Обновить статус» показывает корректный итог с путём к mp4.
7. Тесты зелёные (unit на подсчёт partial-итога, на sanation, на идемпотентность
   running-job).

## Связанные материалы

- [[project_factory_quality_defects_20260709]] — источник ДЕФЕКТА 0 и дефектов 1-3.
- [[project_factory_state_20260708]] — состояние фабрики.
- Образец: `HunterJob` + `backend/agents/hunter/jobs.py` (make_flush_callback, sanation).
- [[feedback_thin_ui]], [[feedback_parallel_worktree_isolation]].
