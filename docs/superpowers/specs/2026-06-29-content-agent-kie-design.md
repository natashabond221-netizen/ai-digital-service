# Агент-Контентщик + KieClient — дизайн

**Дата:** 2026-06-29
**Статус:** дизайн утверждён, ожидает плана реализации
**Ревью советника (2026-06-29):** внесены поправки по итогам ревью — помечены
маркером `[review-2026-06-29]`. Затрагивают: event-loop httpx (§4), таймаут polling
(§4), счётчик ротации (§5), скачивание медиа (§5/§7), абсолютный MEDIA_DIR (§4),
типизацию State (§5), дедуп запусков (§8). Уроки прошлых багов проекта вынесены явно.
**Контекст:** автоматизация Instagram-витрины AI Digital Service (вариант «аккаунт как живая
демонстрация продукта»). Канал — витрина доверия, не основной лидоген. Лицо — бренд.
Ресурс — полная автоматизация генерации контента через собственную платформу.

---

## 1. Цель

Модуль платформы, который автономно генерирует черновики контента для Instagram
(текст поста + обложка-картинка + Reels-видео) через KIE API и складывает их на
ручное ревью. Сам процесс генерации становится мета-кейсом продукта («этот контент
собрал наш AI-агент»).

**Не входит в задачу (явно):**
- Автопубликация в Instagram (Graph API) — человек публикует руками.
- Календарь-планировщик как отдельная сущность — тему выбирает лёгкая ротация.
- MCP-обёртка — KIE подключается как обычный httpx-сервис (как OpenRouter/DaData).
  MCP откладывается до момента, когда им оборачивается вся платформа.

---

## 2. Критерии успеха

1. Запуск агента (auto или manual) создаёт запись в `content_drafts` со статусом `review`.
2. Happy path: черновик содержит текст + локально скачанную обложку + локально
   скачанный Reels.
3. Degraded path: если KIE недоступен, черновик **всё равно создаётся** с текстом;
   `image_path=None`, `video_status="failed"`. Система не падает (принцип CLAUDE.md).
4. Текст поста фатален: без него агент останавливается (ядро контента).
5. Тесты зелёные, KIE-сеть замокана (не жжём кредиты, не флакаем).

---

## 3. Состав модуля

```
backend/services/
└── kie_client.py          # NEW. httpx-обёртка над KIE jobs-API (create + poll)

backend/agents/content/    # NEW. Агент-контентщик (паттерн consultant)
├── __init__.py
├── state.py               # ContentState (TypedDict)
├── nodes.py               # 5 узлов графа
├── graph.py               # сборка StateGraph + compile()
├── prompts.py             # промпт текста поста по рубрике/нише
├── rotation.py            # выбор следующей пары рубрика+ниша по кругу
└── config.py              # рубрики, ниши, KIE-модели, таймауты, пути

alembic/versions/
└── YYYYMMDD_HHMM_content_drafts.py   # NEW. Таблица content_drafts

backend/db/models.py       # EDIT. + класс ContentDraft (Mapped/mapped_column)

tests/
├── test_kie_client.py     # NEW
├── test_content_nodes.py  # NEW
├── test_content_rotation.py  # NEW
└── test_content_graph.py  # NEW (happy + degraded сквозные)
```

### Разделение ответственности

| Юнит | Что делает | Зависимости |
|------|-----------|-------------|
| `kie_client.py` | «тупой» технический клиент: задача по `(model, input)` → URL результата (+polling). Не знает про ниши/Instagram. | `httpx`, `KIE_API_KEY` |
| `content/` агент | бизнес-логика: тема → текст → KIE → черновик → БД | `kie_client`, `llm_router`, `pain_mapper.prompts`, БД |
| `content_drafts` | хранит черновики на ревью; источник для ротации | — |

---

## 4. KieClient

### Интерфейс

```python
class KieError(Exception): ...
class KieTimeoutError(KieError): ...

class KieClient:
    """Клиент KIE jobs-API. Ключ из env (KIE_API_KEY).

    Эндпоинты общие для видео и картинок — различие только в (model, input).
    """

    async def create_and_wait(
        self, *, model: str, input: dict, max_wait: int, poll_interval: int,
    ) -> str:
        """Создаёт задачу, поллит до готовности, возвращает URL результата.

        Raises:
            KieTimeoutError: результат не готов за max_wait.
            KieError: задача упала (state=fail) / сетевой/HTTP сбой / кривой ответ.
        """
```

Один метод на видео и картинку. Клиент **бросает** при ошибке — решение «фатально или
graceful» принимает узел агента, не клиент.

> **[review-2026-06-29] Event-loop.** `httpx.AsyncClient` создаётся **per-call**
> (внутри `create_and_wait`, через `async with`), НЕ как атрибут-синглтон клиента.
> Прямой урок проекта: DaData-клиент привязался к закрытому event loop от
> `asyncio.run()` → повторные прогоны давали 0 (фикс 80be731, 2026-06-01). Контентщик
> стартует из разных мест (cron/скрипт/Streamlit), поэтому синглтон-клиент здесь —
> та же мина.

### Реестр фактов KIE (из docs.kie.ai, 2026-06-29)

| Параметр | Значение |
|----------|----------|
| Base URL | `https://api.kie.ai` |
| Создать | `POST /api/v1/jobs/createTask` body `{"model","input"}` |
| Опросить | `GET /api/v1/jobs/recordInfo?taskId=...` |
| Заголовки | `Authorization: Bearer <KIE_API_KEY>`, `Content-Type: application/json` |
| Видео-модель | `bytedance/seedance-2` |
| Картинка-модель | `google/nano-banana` |
| Статусы (`data.state`) | `waiting` / `queuing` / `generating` → поллим; `success` / `fail` → выход |
| Результат | `data.resultJson` (**строка JSON**) → `resultUrls[0]` |
| Ошибка | `data.failCode` / `data.failMsg` |
| Медиа живёт | **14 дней** → агент скачивает файл локально |
| Rate limit | 20 req / 10 сек, иначе HTTP 429 |
| Ошибка авторизации | `{"code":401,"msg":"..."}` |

### Polling (внутри create_and_wait)

```
0. start = time.monotonic()                # [review] монотонные часы, не time.time()
1. POST createTask {model, input}          → data.taskId
2. loop:
   - if time.monotonic() - start > max_wait → raise KieTimeoutError   # [review] проверка ДО запроса
   - GET recordInfo?taskId=...            → data.state
   - state == "success"  → parse data.resultJson → return resultUrls[0]
   - state == "fail"     → raise KieError(failMsg)
   - state in (waiting/queuing/generating):
        sleep(poll_interval)
```

> **[review-2026-06-29] Таймаут.** `elapsed` считается от `time.monotonic()` (скачок
> NTP не сломает таймаут). Проверка лимита — в начале итерации, ДО `sleep`, иначе при
> медленном/висящем `recordInfo` реальное ожидание = `max_wait + n×(время запроса)`.
> Отдельно: на **каждый** httpx-запрос (`createTask`/`recordInfo`) ставится свой
> `timeout=` (например 30с) — иначе зависший сокет игнорирует `max_wait` целиком.

`callBackUrl` НЕ передаём (polling-режим).

### Обработка ошибок (паттерн проекта — как llm_router)

| Ситуация | Поведение |
|----------|-----------|
| Сетевой сбой / 5xx | retry с backoff (2–3 попытки) → `KieError` |
| HTTP 429 | retry с backoff → `KieError` |
| HTTP 401 / 4xx | сразу `KieError` (retry бесполезен) |
| `state=fail` | `KieError(failMsg)` |
| `max_wait` превышен | `KieTimeoutError` |
| Кривой/пустой JSON | `KieError` |

Всё сетевое — в `try/except`.

### Конфигурация

`.env`:
```
KIE_API_KEY=...        # уже сохранён (правило: ключи только в .env)
```

`backend/agents/content/config.py`:
```python
KIE_BASE_URL        = "https://api.kie.ai"
KIE_IMAGE_MODEL     = "google/nano-banana"
KIE_VIDEO_MODEL     = "bytedance/seedance-2"
VIDEO_POLL_INTERVAL = 5     # сек
VIDEO_MAX_WAIT      = 180   # сек
IMAGE_POLL_INTERVAL = 3
IMAGE_MAX_WAIT      = 60
# [review-2026-06-29] АБСОЛЮТНЫЙ путь от корня проекта, не относительный к cwd.
# Cron/Docker стартуют с другим cwd → файлы улетят, а image_path в БД станет
# неразрешимым. Узел делает mkdir(parents=True, exist_ok=True) перед скачиванием.
MEDIA_DIR           = Path(__file__).resolve().parents[3] / "media" / "content_drafts"
```
Модели в конфиге — смена Seedance→Kling/Veo одной строкой, без правки клиента.

---

## 5. Граф LangGraph (агент content/)

### Состояние

```python
class ContentState(TypedDict):
    # вход
    trigger: str               # "auto" | "manual"
    forced_rubric: str | None
    forced_niche: str | None
    # выбрано ротацией
    rubric: str
    niche: str
    # сгенерировано
    post_text: str
    image_path: str | None
    video_path: str | None
    video_status: str          # "ok" | "failed" | "skipped"
    # результат
    draft_id: str | None
    errors: list[str]
    kie_task_ids: dict[str, str]   # [review] типизировать значения (правило CLAUDE.md)
```

### Поток узлов (линейный, паттерн consultant)

```
select_topic → generate_text → generate_image → generate_video → persist_draft
```

| Узел | Делает | Падение |
|------|--------|---------|
| `select_topic` | manual → forced; auto → `rotation.next_pair()` по последней записи `content_drafts` | — |
| `generate_text` | `prompts` (тон Pain-Mapper, боль ниши) → `llm_router.acomplete()` → `post_text` | **ФАТАЛЬНО** — текст это ядро, нет текста → стоп |
| `generate_image` | `KieClient.create_and_wait(image_model, ...)` → скачать → `image_path` | **graceful** — `image_path=None`, errors+, идём дальше |
| `generate_video` | `KieClient.create_and_wait(video_model, ...)` → скачать → `video_path`, `video_status="ok"` | **graceful** — `video_status="failed"`, errors+, идём дальше |

> **[review-2026-06-29] Скачивание медиа.** Скачивание файла по URL — это **вторая**
> сетевая операция после `create_and_wait`, живёт **в узле** (не в клиенте — клиент
> отдаёт только URL). Её сбой (URL протух / 404 / диск полон) идёт по тому же
> graceful-пути: `image_path=None` / `video_status="failed"`, errors+, дальше. См.
> новый тест в §7.
| `persist_draft` | запись в `content_drafts` (status=`review`), медиа уже скачаны локально | — |

### Принцип деградации по слоям важности

текст (фатально) → картинка (graceful) → видео (graceful). Даже при полном отказе KIE
черновик с текстом создаётся. Реализация принципа CLAUDE.md «система не должна падать,
если стороннее API недоступно».

### Ротация (rotation.py)

5 рубрик × 6 ниш. `next_pair()` берёт **счётчик шага** `step = COUNT(*) из
content_drafts` и возвращает `(rubrics[step % 5], niches[step % 6])`. Без отдельной
таблицы-планировщика — это и есть «агент сам выбирает» лёгким способом (~5 строк, не
планировщик).

> **[review-2026-06-29] Почему счётчик, а не «индекс из последней записи +1».**
> Восстановление позиции из `(last.rubric_idx+1, last.niche_idx+1)` хрупкое: удаление
> черновика, вклинившийся `rejected`, или параллельный запуск сдвигают
> последовательность. `step = COUNT(*)` детерминирован и тривиально тестируется.
> (Если в будущем COUNT тоже поедет из-за удалений — завести явное автоинкрементное
> поле `rotation_step`; для MVP COUNT достаточно.)

Рубрики (порядок ротации): `agent_in_action`, `before_after`, `how_it_works`,
`meta_case`, `niche_pain`.
Ниши (порядок ротации): `sto`, `wholesale`, `furniture`, `legal`, `seller`, `accountant`.

Пустая БД (`step=0`) → стартовая пара = (`agent_in_action`, `sto`). Каждая следующая
запись увеличивает `step` на 1; оси сдвигаются независимо (`step % 5`, `step % 6`).
Длины 5 и 6 взаимно просты (НОК = 30), поэтому пара не повторяется 30 шагов.

---

## 6. Таблица content_drafts

```
content_drafts
─────────────────────────────────────────────────────
id            uuid          PK
created_at    timestamptz   default now()
rubric        text          одна из 5 рубрик
niche         text          одна из 6 ниш
post_text     text          caption
image_path    text NULL     локальный путь скачанной обложки
video_path    text NULL     локальный путь скачанного Reels
video_status  text          ok | failed | skipped
status        text          review | published | rejected (default review)
errors        jsonb         не-фатальные ошибки (диагностика)
kie_task_ids  jsonb         {"image": "...", "video": "..."} для аудита в KIE /logs
```

- `*_path` (а не URL) — медиа KIE живёт 14 дней, потому скачиваем локально.
- `status` двигает человек: `review → published` / `→ rejected`.
- ротация берёт `step = COUNT(*)` по таблице (см. §5), не последнюю запись.
- модель `ContentDraft` в `backend/db/models.py` (SQLAlchemy 2.0 `Mapped`).
- миграция Alembic `alembic/versions/YYYYMMDD_HHMM_content_drafts.py`.

---

## 7. Тестирование

KIE-сеть **замокана** во всех тестах (быстро, без кредитов, без флака).

**KieClient** (`test_kie_client.py`, мок httpx):
- success после waiting→generating→success → возвращает URL
- `state=fail` → `KieError(failMsg)`
- таймаут (всё `generating`, elapsed>max_wait) → `KieTimeoutError`
- двойной парсинг `resultJson` → `resultUrls[0]`
- 429 → retry; 401 → сразу `KieError`

**Узлы** (`test_content_nodes.py`, мок KieClient + llm_router):
- `select_topic`: ротация даёт следующую пару
- `generate_text`: LLM упал → фатально (стоп)
- `generate_image`: KIE упал → `image_path=None`, errors+, идём дальше
- `generate_image`: генерация ОК, но **скачивание упало** → `image_path=None`, errors+, дальше  *(review-2026-06-29)*
- `generate_video`: таймаут → `video_status="failed"`, идём дальше (главный тест деградации)
- `persist_draft`: запись в БД, status=review

**Ротация** (`test_content_rotation.py`): пустая БД → стартовая пара; `step=N` →
ожидаемая пара `(rubrics[N%5], niches[N%6])`; перенос через конец списка; **удаление
средней записи не ломает последовательность** (счётчик по COUNT, не по индексу). *(review-2026-06-29)*

**Сквозные** (`test_content_graph.py`):
- happy: trigger=auto → черновик текст+картинка+видео, status=review
- degraded: KIE целиком лёг → черновик создан с текстом, image_path=None,
  video_status=failed

**Не тестируем (YAGNI):** реальные вызовы KIE, Instagram-публикацию (её нет),
реальное скачивание по сети (мокаем загрузку, проверяем путь).

---

## 8. Открытые вопросы / на потом

- Точный `input` для Reels (resolution/duration/aspect_ratio) — `9:16`, `720p`,
  `duration=10`; уточнить лимиты Seedance при первом боевом прогоне.
- IP-whitelist ключа KIE на проде (VPS) — заметка безопасности, не для MVP.
- Авто-retry зависших видео (по `KieTimeoutError`) — отдельная задача, не MVP.
- 4-недельный календарь с привязкой к датам — если понадобится точное расписание
  вместо ротации по кругу.
- **[final-review-2026-06-29] `task_type="content"` в `generate_text_node`** не определён
  в `MODEL_CHAINS` → штатный fallback на `"analyst"`-цепочку (Claude). Решено оставить:
  аналитическая цепочка для текста поста подходит, отдельная content-цепочка — лишняя
  сложность без причины. Если тон постов потребует своей модели — завести `"content"`
  в `MODEL_CHAINS`.
- **[review-2026-06-29] Дедуп запусков (защита кредитов KIE).** Cron + человек
  одновременно, или cron перекрывается сам с собой при зависшем видео (180с) →
  уходят два платных задания. Риск денежный, не репутационный. На потом: лок «один
  running-черновик за раз» (advisory-lock, как в outreach). Урок-аналог —
  ASOIK triple-send (idempotent-паттерн). Для MVP при ручном/одиночном cron — терпимо.
