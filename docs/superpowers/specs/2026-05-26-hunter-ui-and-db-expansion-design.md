# Hunter UI + расширение БД — дизайн

**Дата:** 2026-05-26
**Спринт:** Sprint 13
**Статус:** draft
**Базируется на:** Sprint 11 backlog (`project_sprint11_hunter_ui_backlog.md`) — «кнопка Поиск лидов в Streamlit (РФ + города), СНГ отложен»

## Цель

Дать оператору запускать Hunter из Streamlit (вкладка «Hunter»), видеть прогресс и историю запусков, а в БД хранить ровно столько метаданных, чтобы потом отвечать на вопросы «откуда этот лид» и «что нашёл этот запуск».

Никаких новых источников лидов, никакого MAS-рефакторинга — Hunter остаётся монолитом, как сейчас.

## Контекст и причины

**Сегодня:**
- Hunter запускается только из CLI (`python -m backend.agents.hunter.runner`) или через `docker compose run` на VPS вручную.
- Регионы и ОКВЭДы зашиты в `settings` через env. Чтобы поискать другой регион — надо менять `.env` и перезапускать.
- В `leads` нет читаемого региона (только `region_kladr` — 13-значный код).
- В `leads` нет поля «источник» — не отличить компанию, импортнутую из АКАР, от найденной Hunter'ом.
- История запусков Hunter'а не сохраняется — невозможно ответить «когда я последний раз искал юристов в Перми и сколько вернулось».

**Что хотим:**
- Кнопка «Запустить Hunter» в UI с пресетами ниш (СТО / Мебель / Юристы / Опт), кастомными ОКВЭДами и выбором региона из dropdown.
- Прогресс-бар (fetched / accepted / rejected) с обновлением раз в 2с.
- Защита от двойного запуска и от слива квоты DaData.
- В карточке лида видно регион + город по-человечески и из какого запуска Hunter'а пришёл.

**Почему не сейчас:**
- Bulk-параллельный режим (несколько jobs одновременно) — не нужен, оператор один.
- Celery/Redis — overkill, FastAPI BackgroundTasks хватает.
- Полная декомпозиция Hunter на MAS (Lead Finder / Enricher / Critic) — текущий монолит работает (80% open-rate на пермском пилоте), CLAUDE.md §3 запрещает рефакторить ради рефакторинга.

## Архитектура

```
Streamlit "Hunter" tab
   ├─ niche preset dropdown (СТО / Мебель / Юристы / Опт / Custom)
   ├─ ОКВЭДы (free-text если Custom; preset подставляет список)
   ├─ region dropdown (из GET /hunter/regions)
   ├─ count_per_okved (1..1000, default 100)
   └─ [Запустить поиск]
        │
        ▼
POST /hunter/run {okveds, region_kladr, count_per_okved, enrich}
   ├─ validate: okveds непустой, region_kladr ∈ regions, count_per_okved ≤ 1000
   ├─ 409 если SELECT * FROM hunter_jobs WHERE status='running' вернул строку
   ├─ INSERT hunter_jobs(id, status='running', params, started_at=now(),
   │     last_seen_at=now(), stats={fetched:0,accepted:0,rejected:0,errors:0})
   └─ BackgroundTasks(run_hunter_job(job_id))
        │
        ▼
run_hunter_job(job_id):
   try:
       _flush = make_flush_callback(job_id)   # batched updater
       run_hunter(..., on_progress=_flush)
       _flush(stats, force=True)              # финальный sync
       UPDATE hunter_jobs SET status='done', finished_at=now()
   except Exception as e:
       logger.exception(...)
       UPDATE hunter_jobs SET status='failed', finished_at=now(),
                              error_msg=str(e)[:500]
        │
        ▼
Streamlit (streamlit-autorefresh каждые 2с, только зона прогресса):
   GET /hunter/jobs/{id} → st.progress + статистика + топ-причины отсева
   when status='done': кнопка «Открыть в Inbox с фильтром по этому запуску»

При старте FastAPI (lifespan):
   UPDATE hunter_jobs
   SET status='failed', finished_at=now(),
       error_msg='heartbeat timeout (FastAPI restart while running)'
   WHERE status='running' AND last_seen_at < now() - interval '2 minutes'
```

### Throttling прогресса

`_flush` обновляет БД только если **с прошлого flush'а прошло ≥ 5 секунд ИЛИ обработано ≥ 10 suggestion'ов**. Это снижает MVCC bloat в `hunter_jobs` и сетевой overhead. Внутри runner.py хранится in-memory `HunterStats` (уже есть) — callback дёргается из `_process_one` после каждой компании, но запись в БД триггерится по условию.

Каждый flush обновляет `last_seen_at = now()` — это одновременно индикатор «процесс жив» для sanation.

### Sanation при старте FastAPI

В `app.add_event_handler("startup", ...)` (или lifespan) один UPDATE: все `status='running'` со `last_seen_at < now() - 2 minutes` → `status='failed'` с `error_msg='heartbeat timeout'`. Закрывает риск «BackgroundTasks умер вместе с процессом».

### Защита от двойного запуска

Простая: SELECT по `WHERE status='running'`. Гонка двух одновременных POST маловероятна (один оператор), но если случится — частичное unique-нарушение не страшно (две job'ы выполнятся параллельно, дедуп по INN внутри `run_hunter` через `seen_inns` локален, но Postgres-уровневая дедупликация при upsert по INN всё равно сработает). На MVP принимаем риск; если станет проблемой — добавим Postgres advisory lock.

## Защита от регресса воронки при повторном Hunter-запуске

Hunter — идемпотентен по `inn`. Повторный запуск по тем же ОКВЭД+регион встречает компании, по которым мы уже ведём работу. Текущий `_upsert_lead()` (`backend/agents/hunter/runner.py:301`) бесконтрольно перезаписывает `stage`, что ломает воронку: лид со `stage=REPLIED_HOT` после повторного Hunter-прогона получит обратно `stage=DISCOVERED`, и Re-engagement Agent / outreach попытаются дожать его как нового.

### Правило 1. Селективный UPSERT — сохраняем состояние воронки

`_upsert_lead()` в `ON CONFLICT (inn) DO UPDATE` обновляет:

- **Всегда (свежие данные DaData полезны):**
  - `name`, `name_full`, `okved_main`, `okveds_extra`, `state_status`
  - `revenue_rub`, `employees`, `registration_date`
  - `region_kladr`, `region_name`, `city`, `address`
  - `phone`, `email` — но только если новое значение непустое **и** старое было NULL (не затираем актуальные контакты, добытые Researcher'ом)
  - `features` — пересчитываем заново
  - `fio_director` — если новое непустое и старое было NULL
  - `weights_version`, `is_potential_reseller`

- **С условием — `stage`:**
  ```python
  stage = excluded.stage WHERE leads.stage IN ('discovered', 'rejected_by_icp')
  ```
  Разрешённые переходы:
  - `DISCOVERED → DISCOVERED` (no-op)
  - `REJECTED_BY_ICP → DISCOVERED` (компания «исправилась», прошла ICP — даём шанс)
  - `DISCOVERED → REJECTED_BY_ICP` (компания деградировала по ICP)
  - `REJECTED_BY_ICP → REJECTED_BY_ICP` (no-op)

  Любое значение `stage` ∉ {DISCOVERED, REJECTED_BY_ICP} **не трогаем**. Это `BRIEFED, MEETING_REQUESTED, SOW_GENERATED, REPLIED_HOT, REPLIED_COLD, EXCLUDED, ...` — всё, что значит «с лидом начали работу».

- **С условием — `source_run_id`:**
  ```python
  source_run_id = excluded.source_run_id
    WHERE leads.stage = 'discovered' AND leads.last_outreach_at IS NULL
  ```
  Если с лидом ещё не начали работу — привязываем к свежему запуску. Иначе оригинальная атрибуция первого запуска сохраняется (это важно для аналитики «какой Hunter-запуск принёс конверсию»).

- **Никогда не трогаем (живут своей жизнью):**
  - `last_outreach_at` (управляется `safe_send_email`)
  - `enrichment` (мерж только аккуратный, тут — оставляем существующий)
  - `created_at`
  - `source` (тоже оригинальное — лид мог быть `akar`, и переход на `hunter:dadata` неправдив)

### Правило 2. Счётчик `already_contacted_skipped`

В `HunterStats` добавляется поле:

```python
@dataclass
class HunterStats:
    fetched: int = 0
    rejected_by_icp: int = 0
    accepted: int = 0
    enriched: int = 0
    errors: int = 0
    already_contacted_skipped: int = 0   # NEW
    rejection_reasons: dict[str, int] = field(default_factory=dict)
```

Перед `_upsert_lead()` `_process_one` дёргает быстрый SELECT по INN — если найден и
```python
already_contacted = (
    existing.stage != LeadStage.DISCOVERED  # не Discovered/Rejected — в работе
    or existing.last_outreach_at is not None  # либо хоть одно письмо ушло
)
```
то `stats.already_contacted_skipped += 1`. **Лид всё равно upsert'ится** (свежие контакты полезны), счётчик — для UI-видимости.

В Streamlit на форме прогресса — пятая metric-карточка «Уже в работе: X».

### Что вынесено за рамки Sprint 13

**90-day email dedup перед отправкой** — отдельный пункт backlog для расширения Sprint 9 `safe_send_email` (`backend/services/outreach_sender.py`):

> Перед INSERT в `outreach_attempts` и вызовом UniSender API — SELECT 1 FROM `outreach_attempts` WHERE `to_email = :email` AND `sent_at > now() - interval '90 days'` AND `status='sent'`. Если найдено — log warning + return без отправки.

Причина выноса: в Sprint 13 мы не строим «селектор очереди рассылки». Отправка писем сейчас идёт через UI-кнопку `POST /leads/{inn}/pitch/send`, скрипт `scripts/send_pilot.py` и Re-engagement Agent — у каждого свой селектор. Универсальный dedup правильнее делать на уровне `safe_send_email`, через который рано или поздно пройдут все три пути (Re-engagement уже использует, остальные — техдолг, см. `feedback_send_pitch_techdebt.md`).

## Компоненты

### 1. БД: новая таблица `hunter_jobs`

```python
class HunterJob(Base):
    __tablename__ = "hunter_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    # 'running' / 'done' / 'failed'

    params: Mapped[dict] = mapped_column(JSONB, nullable=False)
    # {okveds: [...], region_kladr: "...", count_per_okved: int, enrich: bool}

    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # {fetched:int, accepted:int, rejected_by_icp:int, errors:int, enriched:int,
    #  already_contacted_skipped:int,
    #  rejection_reasons:{bucket:count}}

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_msg: Mapped[str | None] = mapped_column(String(512))
```

Partial index для быстрого `WHERE status='running'`:
```sql
CREATE INDEX ix_hunter_jobs_running ON hunter_jobs (started_at)
WHERE status = 'running';
```

### 2. БД: новые поля в `leads`

```python
region_name: Mapped[str | None] = mapped_column(String(255))  # "Пермский край"
city: Mapped[str | None] = mapped_column(String(255))         # "Пермь"
source: Mapped[str] = mapped_column(String(32), nullable=False, server_default="manual")
# 'hunter:dadata' / 'akar' / 'permtpp' / 'manual'
source_run_id: Mapped[uuid.UUID | None] = mapped_column(
    UUID(as_uuid=True),
    ForeignKey("hunter_jobs.id", ondelete="SET NULL"),
    nullable=True,
    index=True,
)
```

Обратная совместимость: для существующих 39+ лидов после миграции `source='manual'`, `source_run_id=NULL`. Импортёры `akar_importer.py` / `permtpp_importer.py` должны проставлять `source='akar'` / `source='permtpp'` соответственно (1 строка кода каждый).

Hunter из DaData: `source='hunter:dadata'`, `source_run_id=<job_id>`. Параметр `job_id` пробрасывается в `run_hunter()` и через `_upsert_lead()`.

Парсинг `region_name`/`city`: DaData возвращает `address.data.region` и `address.data.city` (или `settlement` для сёл). Расширяем `_extract_lead_from_dadata()`.

### 3. БД: справочник `regions`

```python
class Region(Base):
    __tablename__ = "regions"
    kladr_id: Mapped[str] = mapped_column(String(13), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    federal_district: Mapped[str | None] = mapped_column(String(64))
```

Seed-миграция: 85 субъектов РФ (из официального справочника КЛАДР, формат `7700000000000` для Москвы и т.д.). Заливается в Alembic data-миграцию (статичный список, файл ~85 строк).

### 4. API: `backend/api/hunter.py` (новый роутер)

```
POST /hunter/run                     → 202 {job_id} / 409 {detail: "running job exists"}
GET  /hunter/jobs/{id}               → {id, status, params, stats, started_at,
                                         last_seen_at, finished_at, error_msg}
GET  /hunter/jobs?limit=20           → последние N запусков (для истории в UI)
GET  /hunter/regions                 → [{kladr_id, name, federal_district}]
GET  /hunter/niche-presets           → [{key, label, okveds:[...], description}]
```

`niche-presets` — Python-константа `NICHE_PRESETS` в `backend/api/hunter.py` (не БД, не отдельный YAML/JSON — меняется редко, добавление пресета = 1 PR с правкой константы). Базовые пресеты:
- `auto_service` — СТО, `45.20`
- `furniture` — мебель, `31.0`, `31.01`, `31.02`, `31.09`
- `legal` — юристы, `69.10`
- `wholesale` — опт, `46.*` (несколько подкатегорий)
- `manufacturing` — производство, `25.*`, `28.*`
- `custom` — пользовательские ОКВЭДы

Точный список ниш — из существующего `niche_routing` (см. `feedback_pain_mapper_v97_all_niches.md` и v10 routing).

### 5. Streamlit: новый таб «Hunter»

В `frontend/streamlit_app.py` добавляется 4-й таб. Структура:

```python
with tab_hunter:
    # 1. Форма запуска
    preset = st.selectbox("Ниша", [...])
    okveds = (preset_okveds if preset != 'custom'
              else st.text_input("ОКВЭДы через запятую"))
    region = st.selectbox("Регион", regions_options)
    count = st.number_input("Лидов на ОКВЭД", 1, 1000, value=100)

    # Кнопка отключена, если есть running job
    running = api_get("/hunter/jobs?status=running&limit=1")
    if running:
        st.warning(f"Уже идёт запуск #{running[0]['id'][:8]}")
        # авто-показ прогресса этого job

    if st.button("Запустить поиск", disabled=bool(running)):
        r = api_post("/hunter/run", {...})
        st.session_state.active_job_id = r["job_id"]

    # 2. Зона прогресса (только она авторефрешится)
    if st.session_state.active_job_id:
        from streamlit_autorefresh import st_autorefresh
        st_autorefresh(interval=2000, key="hunter_progress")
        job = api_get(f"/hunter/jobs/{active_job_id}")
        st.progress(job["stats"]["fetched"] / total_planned)
        col1, col2, col3, col4, col5 = st.columns(5)
        col1.metric("Найдено", job["stats"]["fetched"])
        col2.metric("Прошли ICP", job["stats"]["accepted"])
        col3.metric("Отсеяно", job["stats"]["rejected_by_icp"])
        col4.metric("Уже в работе", job["stats"]["already_contacted_skipped"])
        col5.metric("Ошибок", job["stats"]["errors"])
        # Топ-5 причин отсева
        ...
        if job["status"] == "done":
            st.success("Готово")
            if st.button("Открыть в Inbox"):
                st.session_state.inbox_filter_source_run_id = active_job_id
                # switch tab via query params

    # 3. История запусков (последние 20)
    st.divider()
    st.subheader("История")
    jobs = api_get("/hunter/jobs?limit=20")
    st.dataframe(...)
```

`streamlit-autorefresh` добавляется в `frontend/requirements.txt`.

### 6. Inbox-фильтр по `source_run_id`

В `render_inbox()` (`streamlit_app.py`) добавить фильтр-checkbox «Только из запуска X» (виден когда `st.session_state.inbox_filter_source_run_id` установлен). API `GET /leads` уже принимает фильтры — добавляется query-param `source_run_id`.

### 7. Изменения в `run_hunter()`

```python
async def run_hunter(
    okveds: list[str] | None = None,
    region_kladr: str | None = None,
    count_per_okved: int = 100,
    enrich: bool = True,
    job_id: uuid.UUID | None = None,                # NEW
    on_progress: Callable[[HunterStats], None] | None = None,  # NEW
) -> HunterStats:
```

`_process_one` после каждого suggestion'а вызывает `on_progress(stats)` (если передан). `_upsert_lead` получает `job_id` и пишет в `source_run_id`. `_extract_lead_from_dadata` парсит `region_name` + `city` из адреса.

CLI-режим (`__main__`) продолжает работать без изменений: `job_id=None`, `on_progress=None`.

## Поток данных

1. Оператор открывает таб Hunter, видит dropdown с 85 регионами (из `regions`).
2. Выбирает пресет «Юристы» → ОКВЭДы автозаполняются `["69.10"]`.
3. Выбирает регион «Пермский край» → `region_kladr=5900000000000`.
4. Жмёт «Запустить» → POST /hunter/run.
5. Сервер вставляет hunter_jobs (status=running) и стартует BackgroundTask.
6. Streamlit начинает поллить GET /hunter/jobs/{id}, прогресс растёт.
7. Внутри Hunter каждый принятый/отсеянный лид upsert'ится в `leads`. Перед upsert — SELECT по INN: если лид уже существует и (`stage NOT IN (discovered, rejected_by_icp)` ИЛИ `last_outreach_at IS NOT NULL`) → инкремент `already_contacted_skipped`. UPSERT работает по правилам раздела «Защита от регресса воронки»: обновляются контакты + гео + features, `stage` перезаписывается только из {DISCOVERED, REJECTED_BY_ICP}, `source_run_id` — только если лид в DISCOVERED без outreach.
8. Каждые 10 suggestion'ов (или 5с) — UPDATE hunter_jobs SET stats=..., last_seen_at=now().
9. Hunter завершается → finally: status=done.
10. Streamlit видит status=done → показывает кнопку «Открыть в Inbox с фильтром».
11. Клик → Inbox показывает только лидов этого запуска.

## Обработка ошибок

- **DaData отвалилась посреди запуска** — `run_hunter` ловит exception в `_process_one`, инкрементит `errors`, продолжает. Если упал сам suggest_party — exception всплывает в `run_hunter_job`, который ставит `status='failed'`.
- **FastAPI ребутнулся посреди запуска** — sanation на startup переводит зависшие job'ы в `failed`.
- **БД недоступна посреди flush'а** — flush ловит exception (logger.exception), не падает; `run_hunter` продолжает. Стат-метрики локально точные, в БД отстают, но в `finally` финальный flush попытается ещё раз.
- **Двойной POST /hunter/run** — 409 от первой проверки. Если две гонки прошли проверку (маловероятно) — обе job'ы стартуют, лиды upsert'ятся атомарно (Postgres ON CONFLICT), `source_run_id` запишется по выигравшей транзакции для каждого лида. Не страшно.
- **Stale `running` job висит** — sanation на следующем рестарте FastAPI; вручную через `UPDATE hunter_jobs SET status='failed' WHERE id=...`.
- **Пустые ОКВЭДы / невалидный region** — 422 от Pydantic.
- **count_per_okved > 1000** — 422.
- **streamlit-autorefresh не установлен** — graceful fallback: показываем «Обновите страницу для прогресса», без авторефреша.

## Тестирование

- **Unit:**
  - `_extract_lead_from_dadata` правильно парсит `region_name`, `city` из адреса DaData (fixture с разными форматами: город, посёлок, район).
  - `_flush_progress` пишет в БД только если истёк интервал или счётчик.
  - `_upsert_lead(job_id=...)` проставляет `source_run_id` и `source='hunter:dadata'`.
- **API:**
  - POST /hunter/run без running → 202, INSERT в hunter_jobs.
  - POST /hunter/run с running → 409.
  - POST /hunter/run с count=2000 → 422.
  - GET /hunter/jobs/{id} → JSON с актуальным status и stats.
  - GET /hunter/regions → 85 элементов.
- **Lifespan:**
  - Тест: вставляем job со `status=running, last_seen_at=now() - 3min`, дёргаем startup, ожидаем `status=failed`.
- **Integration (опционально, помечен xfail или skip без DaData ключа):**
  - Полный e2e: POST /hunter/run на 1 ОКВЭД, count=5 → finishes within 30s → 5 лидов с `source_run_id` в `leads`.
- **Streamlit:**
  - Ручной smoke: запуск, отображение прогресса, кнопка «Открыть в Inbox». Полноценные UI-тесты не пишем (исторически проект их не имеет).

## Безопасность

- `/hunter/*` endpoint'ы — за basic-auth, как и остальные admin-API (см. `deploy/nginx/...`). Никаких новых секретов.
- DaData ключ уже в `settings.dadata_api_key` / `.env`, не меняется.
- `params` в hunter_jobs могут хранить произвольный JSONB, но валидация на входе строгая (Pydantic). XSS невозможен — Streamlit рендерит через нативные виджеты.
- `error_msg` обрезаем до 500 символов, чтобы случайный traceback не унёс БД.

## Что НЕ делаем в Sprint 13

- Поиск по СНГ (Беларусь / Казахстан / Узбекистан) — отложено, нужен другой источник, не DaData.
- Decomposition Hunter на MAS (Lead Finder / Enricher / Critic) — отложено до момента, когда понадобится второй источник или отдельный кэш.
- Pre-check баланса DaData перед стартом — отложено, hard cap покрывает.
- Параллельные запуски — отложено, оператор один.
- Cancel-кнопка («остановить запуск») — отложено; вручную через UPDATE при необходимости.
- DaData autocomplete для ОКВЭДов — отложено, пресеты + free-text покрывают 90% случаев.
- **90-day email dedup в `safe_send_email`** — выносится в отдельный backlog-пункт (расширение Sprint 9). См. раздел «Защита от регресса воронки → Что вынесено за рамки Sprint 13». Причина: в Sprint 13 не строится «селектор очереди рассылки»; dedup правильнее на уровне `safe_send_email`, через который рано или поздно пройдут все три текущих пути отправки.

## Контрольный чек-лист готовности

- [ ] Миграция `hunter_jobs` + новые поля в `leads` + `regions` + seed 85 регионов применилась локально и в проде.
- [ ] CLI-режим Hunter работает без регрессии (`python -m backend.agents.hunter.runner` создаёт лиды с `source='hunter:dadata'`, но `source_run_id=NULL`).
- [ ] POST /hunter/run возвращает job_id, BackgroundTask стартует, hunter_jobs строка появилась.
- [ ] Streamlit отрисовывает форму с пресетами и регионами, кнопка отключена при наличии running.
- [ ] Прогресс обновляется каждые 2с без полной перезагрузки страницы.
- [ ] При искусственном ребуте FastAPI посреди запуска — после рестарта job в `failed`.
- [ ] В карточке лида в Inbox видно регион + город по-человечески, и из какого запуска он пришёл.
- [ ] Кнопка «Открыть в Inbox» после завершения фильтрует список по `source_run_id`.
- [ ] Тест: лид со `stage=REPLIED_HOT` + `last_outreach_at=NOT NULL` после повторного Hunter-прогона по тому же ИНН сохраняет `stage` и оригинальный `source_run_id`; контакты/гео обновлены.
- [ ] Тест: лид со `stage=REJECTED_BY_ICP` после повторного прогона, где ICP теперь пропускает — переходит в `DISCOVERED`, `source_run_id` обновлён на новый.
- [ ] Тест: счётчик `already_contacted_skipped` инкрементится для лидов, по которым уже шла работа (stage > Discovered или last_outreach_at NOT NULL).
