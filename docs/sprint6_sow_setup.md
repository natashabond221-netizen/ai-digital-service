# Sprint 6 — SoW-Architect (генерация ТЗ в PDF): чеклист сборки

> Цель спринта: после стадии `BRIEFED` система автоматически собирает персонализированное техническое задание (Scope of Work) под клиента → Claude Sonnet 4.5 формирует архитектуру и обоснование → runner инжектирует цены из `pricing.yaml` (LLM их НЕ выводит) → WeasyPrint рендерит PDF в `outputs/sow/` → менеджер в Inbox видит карточку, проверяет, утверждает.
>
> Главный принцип: **human-in-the-loop** на дорогих документах. PDF не уходит клиенту автоматически — только после `approve` менеджером.

---

## 1. Что готово в коде

| Слой | Файл | Что делает |
|---|---|---|
| LLM-цепочка | [backend/core/llm_router.py](../backend/core/llm_router.py) | `task_type="sow_architect"` → Claude Sonnet 4.5 через OpenRouter, без silent fallback |
| Прайсинг | [backend/config/pricing.yaml](../backend/config/pricing.yaml) + [pricing.py](../backend/config/pricing.py) | 4 пакета + 10 add-on'ов с triggers, Pydantic-loader |
| Pydantic-схемы | [backend/agents/sow_architect/schema.py](../backend/agents/sow_architect/schema.py) | `LLMSowOutput` (extra="forbid" — запрет цифр от LLM) + `SowDraft` (финал с инжектом) |
| Промпты | [prompts.py](../backend/agents/sow_architect/prompts.py) | `get_system_prompt()` + `get_validator_system_prompt()` (hot-reload settings) |
| Enricher | [enricher.py](../backend/agents/sow_architect/enricher.py) | `suggest_addons()` + `detect_current_stack()` — детерминированный whitelist |
| Confidence | [confidence.py](../backend/agents/sow_architect/confidence.py) | 0.4·completeness + 0.3·specificity + 0.3·pain_coverage |
| Runner | [runner.py](../backend/agents/sow_architect/runner.py) | Pipeline LLM → validator → retry → pricing → confidence → save → render |
| Renderer | [renderer.py](../backend/agents/sow_architect/renderer.py) + [templates/sow.html](../backend/agents/sow_architect/templates/sow.html) + [sow.css](../backend/agents/sow_architect/templates/sow.css) | Jinja2 + WeasyPrint, A4, Inter/#1E3A8A, page-breaks, Internal Draft watermark |
| ORM + миграция | [models.py](../backend/db/models.py) + [20260513_1000_sprint6_sow_drafts.py](../alembic/versions/20260513_1000_sprint6_sow_drafts.py) | Стадия `sow_generated` + таблица `sow_drafts` (версионируемая, с `prompt_version` колонкой) |
| API | [backend/api/sow.py](../backend/api/sow.py) | 9 endpoints с path-traversal защитой и approve-gate |

---

## 2. .env — что добавить

Все настройки опциональные, но **OpenRouter-ключ обязателен** (без него runner упадёт `LLMChainExhaustedError` на первом же вызове):

```bash
# Обязательно — иначе Claude недоступен
OPENROUTER_API_KEY=sk-or-v1-...

# Порог computed_confidence_score. Ниже — карточка в Inbox горит красным
# (requires_human_review=True). По умолчанию 0.7.
SOW_ARCHITECT_MIN_CONFIDENCE=0.7

# «Enterprise-gate»: при total_rub ≥ порога принудительно requires_human_review=True,
# даже если confidence высокий. Предохранитель на дорогих сделках. По умолчанию 500000.
SOW_FORCE_REVIEW_TOTAL_RUB=500000

# URL публичной оферты — если задан, выводится в PDF в секции «Стоимость».
# Не задан → строка про оферту не показывается.
PUBLIC_OFFER_URL=https://aidigitalservice.ru/oferta
```

---

## 3. Локальная установка зависимостей

WeasyPrint требует системные либы — на macOS-dev ставим через brew:

```bash
brew install pango cairo libffi
source .venv/bin/activate
pip install -r backend/requirements.txt
```

Проверка:
```bash
python -c "from weasyprint import HTML; print('OK')"
```

В Docker всё подхватится автоматически — нужные либы (`libpango`, `libcairo`, `libharfbuzz`, `fonts-inter`) уже прописаны в [Dockerfile](../Dockerfile).

---

## 4. Применить миграцию

```bash
source .venv/bin/activate
alembic upgrade head
```

Что произойдёт:
- В enum `lead_stage` добавится значение `sow_generated`.
- Создастся таблица `sow_drafts` с колонками `version_number`, `source`, `draft_json` (JSONB), `pdf_path`, `prompt_version`, `computed_confidence_score`, `requires_human_review`, `approved_by_human`, и т.д.
- Будут созданы 3 индекса: `lead_inn`, `review_queue` (для Inbox), `prompt_version` (для аналитики «какие ТЗ на старом промпте»).

---

## 5. Пакеты в pricing.yaml — что править

Если меняешь прайс — правишь **только** [backend/config/pricing.yaml](../backend/config/pricing.yaml), код не трогаешь. Изменения подхватятся при следующем рестарте процесса (cached через `@cache`).

**Что критично НЕ путать:**
- `version: "v1"` — версия прайс-листа. Бамп при существенной смене цен. В `sow_drafts.draft_json.pricing.pricing_config_version` сохраняется версия на момент генерации каждой версии (историчность цен).
- `packages.{name}.base_price` — placeholder-цены 250 000 / 350 000 / 320 000 / 380 000 ₽. Замени под реальный прайс.
- `addons[*].triggers` — список подстрок (lowercase), при которых enricher автоматически предлагает add-on клиенту. Whitelist, защита от галлюцинаций LLM.

После правки YAML — **рестарт процесса** (cached loader). Старые ТЗ в БД остаются с прежними ценами (историчность).

---

## 6. Как использовать — два режима

### Режим A: ручной (рекомендую для Sprint 6)

Оператор в Inbox видит лида со стадией `BRIEFED`. Дёргает API:

```bash
# Запустить генерацию
curl -X POST http://localhost:8001/leads/7707123456/sow/generate

# Polling статуса
curl http://localhost:8001/leads/7707123456/sow/jobs/{job_id}

# Когда status=done — посмотреть версию
curl http://localhost:8001/leads/7707123456/sow/versions

# Скачать PDF
curl http://localhost:8001/leads/7707123456/sow/1/pdf -o sow.pdf

# Утвердить (только если pdf_path соответствует JSON!)
curl -X POST http://localhost:8001/leads/7707123456/sow/1/approve \
  -H 'Content-Type: application/json' \
  -d '{"approved_by": "manager@aidigitalservice.ru"}'
```

Swagger UI на http://localhost:8001/docs — все 9 эндпоинтов с примерами.

### Режим B: автоматический (cron / GitHub Action)

CLI-батчер обрабатывает все BRIEFED-лиды разом:

```bash
source .venv/bin/activate

# Все BRIEFED с score ≥ briefer_score_threshold, лимит 20
python -m backend.agents.sow_architect.runner --batch

# Только самые горячие (score ≥ 8), лимит 5
python -m backend.agents.sow_architect.runner --batch --min-score=8 --limit=5

# Отладка одного лида
python -m backend.agents.sow_architect.runner 7707123456
```

Idempotency: если у лида уже есть запись в `sow_drafts` — пропускается. Для перегенерации — `/regenerate` (создаст новую версию, старые сохранит).

---

## 7. **Как перегенерировать ТЗ, если клиент изменил вводные**

Самая частая операция через 1-2 недели после первой отправки. Шпаргалка:

### 7.1. Если клиент уточнил детали аудита

1. **Обнови данные** в `lead.enrichment.briefer_verdict.raw_answers` (через UI или прямой SQL).
2. **Запусти regenerate**:
   ```bash
   curl -X POST http://localhost:8001/leads/{inn}/sow/regenerate
   ```
3. Будет создана **новая версия** (`source="regenerated"`), старая останется в БД.
4. Проверь PDF: `GET /leads/{inn}/sow/{new_version}/pdf`.
5. Approve, если ок: `POST /leads/{inn}/sow/{new_version}/approve`.

### 7.2. Если хочется поправить **одно слово** без вызова LLM

Это **дешёвый путь** — не платим OpenRouter, не ждём 40 секунд:

1. Получи текущий JSON: `GET /leads/{inn}/sow/{version}`.
2. Отправь `edit` с правкой:
   ```bash
   curl -X POST http://localhost:8001/leads/{inn}/sow/{version}/edit \
     -H 'Content-Type: application/json' \
     -d '{
       "json_override": {
         "summary": "Новый текст summary длиной более 50 символов..."
       },
       "edited_by": "manager@aidigitalservice.ru"
     }'
   ```
3. **Внимание:** после edit `pdf_path=None`, approve будет **запрещён** (409 «render first»).
4. Перерендери PDF: `POST /leads/{inn}/sow/{new_version}/render`.
5. Проверь и approve.

### 7.3. Если первый рендер упал (`last_error_message` содержит «PDF render failed»)

JSON остался в БД, потерян только PDF. Запусти повторный render:

```bash
curl -X POST http://localhost:8001/leads/{inn}/sow/{version}/render
```

Без вызова LLM — переиспользует уже сгенерированный `draft_json`.

### 7.4. Если LLM не справился вообще (`raw_llm_failure`)

В `sow_drafts.last_error_message` будут первые 2000 символов сырого ответа Claude. Используется для отладки промпта.

1. Открой версию: `GET /leads/{inn}/sow/{version}`.
2. Если `draft_json.raw_llm_failure == True` — нельзя `edit`/`render`/`approve`.
3. Единственный путь — **regenerate**: `POST /leads/{inn}/sow/regenerate`.

---

## 8. Что менеджер видит в Inbox

Карточка SoW в Inbox содержит:

| Поле | Откуда | Влияет |
|---|---|---|
| `version_number` | `sow_drafts.version_number` | Сортировка истории версий |
| `source` | `llm` / `regenerated` / `human_edit` | Тег версии в UI |
| `prompt_version` | `SOW_VERSION` на момент генерации | Аналитика «на каком промпте сделано» |
| `computed_confidence_score` | `confidence.py` | **Красная подсветка**, если < `sow_architect_min_confidence` |
| `force_review_reason` | `low_confidence` / `high_total_rub` / `validator_failed` (или комбо) | Почему ТЗ помечено как «требует ревью» |
| `pdf_available` | computed (path traversal + file exists) | Кнопка «Скачать PDF» доступна или нет |
| `approved_by_human` | `sow_drafts.approved_by_human` | Зелёный бейдж «утверждено» |
| `last_error_message` | `sow_drafts.last_error_message` | Если RAW_LLM_FAILURE или render fail |

Внутри PDF при `requires_human_review=True`:
- Красная плашка `INTERNAL DRAFT — НЕ ОТПРАВЛЯТЬ КЛИЕНТУ` на обложке
- `confidence: 0.XX · причина: {reason}` под плашкой
- В футере каждой страницы — то же предупреждение

После `approve` плашка автоматически **исчезает** (PDF не перерендеривается, но `requires_human_review=False` — следующие запросы `/pdf` отдадут тот же файл; если хочется чистого PDF без watermark, нужно `/render` после approve).

---

## 9. API — полный список (9 эндпоинтов)

| Метод | Путь | Когда дёргать |
|---|---|---|
| POST | `/leads/{inn}/sow/generate` | Стадия BRIEFED → первая генерация |
| POST | `/leads/{inn}/sow/regenerate` | Клиент уточнил данные → новая версия |
| GET | `/leads/{inn}/sow/jobs/{job_id}` | Polling статуса BG-задачи |
| GET | `/leads/{inn}/sow/versions` | Все версии лида (DESC по version_number) |
| GET | `/leads/{inn}/sow/{version}` | Полный JSON одной версии |
| GET | `/leads/{inn}/sow/{version}/pdf` | Скачать PDF (FileResponse) |
| POST | `/leads/{inn}/sow/{version}/edit` | Точечная правка без LLM |
| POST | `/leads/{inn}/sow/{version}/render` | Перерендерить PDF без LLM |
| POST | `/leads/{inn}/sow/{version}/approve` | Утверждение менеджером |

---

## 10. Метрики и наблюдаемость

Куда смотреть, если что-то идёт не так:

| Симптом | Где смотреть |
|---|---|
| LLM-ответы тратят много токенов | OpenRouter Activity → фильтр `metadata.task=sow_architect` |
| Подозрительно низкий confidence на новых лидах | SQL: `SELECT prompt_version, AVG(computed_confidence_score) FROM sow_drafts GROUP BY prompt_version;` |
| Долгая генерация | `sow_drafts.draft_json -> 'runtime_stats' -> 'generation_duration_ms'` |
| Сколько retry в среднем | `runtime_stats -> 'llm_retries'` |
| Path Traversal попытки | grep `PATH TRAVERSAL ATTEMPT` в логе |

---

## 11. Финальный чек-лист перед production

- [ ] Применить миграцию: `alembic upgrade head`
- [ ] Поставить системные либы (если деплой не через Docker): `brew install pango cairo libffi` или эквивалент для linux
- [ ] `pip install -r backend/requirements.txt`
- [ ] Прописать в `.env` рабочий `OPENROUTER_API_KEY`
- [ ] Заменить placeholder-цены в `pricing.yaml` на реальные
- [ ] (Опционально) опубликовать публичную оферту, прописать `PUBLIC_OFFER_URL`
- [ ] Прогнать на одном тестовом BRIEFED-лиде: `python -m backend.agents.sow_architect.runner <ИНН>`
- [ ] Глазами проверить итоговый PDF в `outputs/sow/`
- [ ] Подключить Inbox UI к эндпоинтам (Streamlit/React) — это уже Sprint 7+

---

## 12. Что в Sprint 7+ (не делаем сейчас)

- Mermaid-диаграмма архитектуры внутри PDF (Kroki / Playwright pre-render)
- Email-доставка PDF из Outreach-агента после approve
- QR-код на эквайринг в PDF
- Streamlit/React Inbox с кнопками `Generate / Edit / Approve`
- Очистка старых PDF на диске (retention policy)
- Полноценный LangGraph StateGraph (сейчас оркестрация плоская через `LeadStage`)
- Multi-worker безопасный job tracker (сейчас in-memory, single-process)
