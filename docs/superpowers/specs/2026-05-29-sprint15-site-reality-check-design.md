# Sprint 15 — Site Reality Check + Network Detection (design)

> Дата: 2026-05-29
> Контекст: прод-прогон 2026-05-28 (Sprint 14) обнажил две стратегические
> дыры воронки — ОКВЭД из реестра ФНС в 30-40% случаев не отражает реальную
> деятельность компании, и крупные сети возвращаются из DaData как
> региональные филиалы с контактами, которые не достучатся до ЛПР.
> Исходный брейнсторм: [docs/sprint15_brainstorm.md](../../sprint15_brainstorm.md).

## 1. Scope

### В этом спринте

1. **Site Reality Check Agent** — новый агент, дёргает Perplexity Sonar
   через OpenRouter, анализирует сайт компании и возвращает:
   `site_summary`, `network_type` (`hq` / `branch` / `independent`),
   `is_matched`, `confidence`, `branch_of_name`, `evidence` (цитаты).
2. **Новая стадия `LeadStage.REALITY_CHECK_FAILED`** — миграция Alembic.
3. **Новый блок данных** `enrichment.site_reality` (JSONB).
4. **Pain-Mapper v9.8** — использует `site_summary` для персонализации
   pitch'а; при `is_branch_office=True` пишет «мостик к ЛПР» вместо pitch.
5. **Hunter runner** — встраивает Reality Check между `contact_finder` и
   сохранением лида, использует `final_stage_decision` для финального
   выбора стадии.
6. **Streamlit Inbox** — карточка лида показывает блок Site Reality;
   новая вкладка `reality_check_failed`.

### НЕ в этом спринте (явный backlog)

- **Email-domain fallback** (`ekbsales@fiera.ru` → `fiera.ru`) и защита от
  публичных провайдеров (gmail/mail/yandex/…) — Sprint 15.1.
- **`st.column_config.LinkColumn()` для website** в Inbox — Sprint 15.1.
- **Ретро-прогон Reality Check на уже отправленных лидах** — одноразовый
  скрипт после релиза, ретро-метрика «сколько процентов прошлых отправок
  были в нерелевантные компании».
- **Headless-браузер для антибот-сайтов** — Sprint 16+.
- **Поиск ЛПР головного офиса для филиалов сети** — Sprint 16+.

### Критерии успеха

- На прод-прогоне 20+ лидов **≥80%** получают `enrichment.site_reality.site_summary`
  непустым.
- Регрессионный golden test: лид с ОКВЭД `70.22` (консалтинг), но сайтом
  про юридические услуги, при niche=`legal` пропускается как DISCOVERED
  (is_matched=True). Этот тест зафиксирован в отдельном файле.
- Лиды-филиалы (типа АО ФИЕРА / fiera.ru) получают `network_type=branch`
  и попадают в DISCOVERED, не в карантин — но Pain-Mapper v9.8 им
  генерирует асимметричный «мостик к ЛПР» вместо обычного pitch'а.
- `reality_check_failed_count` < 40% от общего объёма прогона
  (sanity check; если выше — промпт слишком строгий или база грязная).

## 2. Архитектура

### 2.1 Новый агент

```
backend/agents/site_reality/
├── __init__.py          # экспорт check_site_reality, SiteRealityResult,
│                        #   и числовые константы (порог confidence, min summary len)
├── runner.py            # async def check_site_reality(...) -> SiteRealityResult
├── prompts.py           # _build_prompt(...) + SITE_REALITY_PROMPT_VERSION
├── models.py            # @dataclass SiteRealityResult + Pydantic _RealityRaw
└── niche_descriptions.py # dict {niche_preset_id: russian_description}
```

### 2.2 Контракт `SiteRealityResult`

```python
@dataclass
class SiteRealityResult:
    inn: str
    site_summary: str | None
    network_type: str | None            # "hq" | "branch" | "independent" | None
    is_matched: bool | None             # None = unknown (fail-soft)
    confidence: float                   # 0.0..1.0; принудительно 0.0 если summary < 30 симв
    branch_of_name: str | None
    evidence: list[str]                 # 0..3 цитат с сайта, каждая ≤ 80 симв
    skip_reason: str | None             # "no_website" | "perplexity_error" | "invalid_json" | "low_contact_quality" | None
    elapsed_ms: int
    prompt_version: str

    def to_enrichment_dict(self) -> dict[str, Any]:
        ...  # пишется в lead.enrichment["site_reality"]
```

### 2.3 Цепочка обогащения (с интеграцией)

```
DaData → 2GIS(off) → hh.ru → Perplexity(contact) → http_probe
   → contact_finder → ContactSearchResult
   → if settings.site_reality_enabled
        and contact_result.website
        and not contact_result.is_low_quality:
          reality_result = await check_site_reality(...)
      else:
          reality_result = None
   → stage = final_stage_decision(contact_result, reality_result)
   → _upsert_lead(stage, enrichment={"contact_search": ..., "site_reality": ...})
```

### 2.4 `final_stage_decision`

Чистая функция в `backend/agents/hunter/runner.py`, легко тестируется без
сети / БД. Сигнатура с явным `None`:

```python
def final_stage_decision(
    contact_result: ContactSearchResult,
    reality_result: SiteRealityResult | None,
) -> LeadStage:
    ...
```

Правила (в порядке проверки):

| # | Условие | Стадия |
|---|---------|--------|
| 1 | `contact_result.chosen_email is None` | DROP (записи нет) |
| 2 | `contact_result.is_low_quality` | LOW_CONTACT_QUALITY |
| 3 | `reality_result is None` (skipped/disabled) | DISCOVERED |
| 4 | `reality_result.skip_reason` != None | DISCOVERED (fail-soft) |
| 5 | `is_matched=False and confidence ≥ 0.7` | REALITY_CHECK_FAILED |
| 6 | `is_matched=False and confidence < 0.7` | DISCOVERED + флаг `low_confidence=True` |
| 7 | `is_matched=True` (включая `network_type=branch`) | DISCOVERED |

**Важно:** филиалы (`network_type=branch`) **не** идут в карантин — они
DISCOVERED, потому что компания целевая, просто нужен другой текст письма.
Различие — на стороне Pain-Mapper v9.8, а не на стороне стадии.

### 2.5 Пропуск Reality Check

Reality Check **не вызывается** в следующих случаях (kill-switch на уровне
hunter runner, до создания клиента Perplexity):

- `settings.site_reality_enabled = False` → `reality_result = None`.
- `contact_result.chosen_email is None` → лид и так DROP.
- `contact_result.website is None` → нечего проверять.
- `contact_result.is_low_quality = True` → лид в LOW_CONTACT_QUALITY, не
  тратим Perplexity на карантин.

Во всех этих случаях `reality_result = None`, и `final_stage_decision`
ведёт себя предсказуемо (правило #3).

### 2.6 Fail-soft внутри агента

- HTTP-ошибка/timeout Perplexity → `SiteRealityResult(skip_reason="perplexity_error", ...)`.
- JSON не распарсился → `skip_reason="invalid_json"`.
- Pydantic-валидация не прошла (тип, диапазон, enum) → то же.
- `site_summary` короче 30 символов или пуст → `confidence` принудительно 0.0,
  `is_matched=None`, `skip_reason="empty_summary"`. Защита от заглушек
  «Сайт временно недоступен». Наличие `skip_reason` гарантирует, что
  `final_stage_decision` поймает такие случаи правилом #4 (DISCOVERED),
  а не попытается интерпретировать `is_matched=None` в правилах #5-#7.
- Никаких retry внутри агента — один вызов на лид.

## 3. Промпт и структура ответа

### 3.1 LLM

Используем `perplexity/sonar` через OpenRouter (тот же клиент, что в
[backend/sources/llm_contact_search.py](../../../backend/sources/llm_contact_search.py)).
Web-search встроен — модель сама открывает сайт. Стоимость ~$0.0008/лид
при ~500 in + ~300 out tokens; бюджет $50 = ~62 500 проверок.

### 3.2 Промпт (черновик)

```
Ты бизнес-аналитик. Изучи сайт компании и ответь СТРОГО в формате JSON.

Компания: {name}
ИНН: {inn}
Сайт: {website}

Наша целевая ниша для этой кампании:
{niche_description}

Открой сайт {website}. Прочитай главную страницу и раздел «О компании»/«Услуги».
Изучи сайт на любом языке (даже если он на английском), но все ответы в JSON
пиши строго на русском языке.

Ответь на 5 вопросов:

1. site_summary: 2-3 предложения о том, чем компания РЕАЛЬНО занимается
   (по сайту, не по реестру). На русском.

2. network_type: одно из:
   - "hq"          — головной офис или самостоятельная компания
   - "branch"      — региональный филиал сети с HQ в другом городе
   - "independent" — невозможно определить, либо одиночный офис малого бизнеса
   Если "branch" — отдельно укажи branch_of_name: имя сети.

3. is_matched: true/false — соответствует ли реальная деятельность компании
   нашей целевой нише, описанной выше? Сравнивай ПО СМЫСЛУ, не по кодам.
   Пример: если ниша «юристы», а на сайте «юр.услуги для бизнеса» — true,
   даже если в реестре ОКВЭД 70.22 «консалтинг».

4. confidence: 0.0..1.0 — насколько ты уверен в is_matched.
   <0.7 если сайт пустой, ботозащищён, не открылся, или активность не ясна.

5. evidence: 1-3 коротких цитаты с сайта (≤80 символов каждая), на которых
   основан вывод. Пустой список если сайт не открылся.

Ответ — РОВНО ОДИН JSON-объект, без markdown-блоков и комментариев:
{
  "site_summary": "...",
  "network_type": "hq|branch|independent",
  "branch_of_name": null,
  "is_matched": true,
  "confidence": 0.85,
  "evidence": ["...", "..."]
}
```

### 3.3 Парсер

1. Regex вырезает первый `{...}`-объект (защита от преамбул вроде
   «Here is the analysis: …»).
2. `json.loads` → при ошибке `skip_reason="invalid_json"`.
3. Pydantic-модель `_RealityRaw` валидирует типы, диапазоны и enum:

```python
class _RealityRaw(BaseModel):
    site_summary: str
    network_type: Literal["hq", "branch", "independent"]
    branch_of_name: str | None = None
    is_matched: bool
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list, max_length=3)
```

4. Пост-валидация: если `len(site_summary) < 30` → `confidence = 0.0`,
   `is_matched = None`.

### 3.4 Версионирование

`SITE_REALITY_PROMPT_VERSION = "v1.0"` в `prompts.py`. Пишется в
`SiteRealityResult.prompt_version` и в `enrichment.site_reality.prompt_version`.
Менять только при правке формулировок (паттерн `PAIN_MAPPER_VERSION`).
При bump'е старые `site_reality.*` остаются как есть — это history.

### 3.5 Источник niche_description

`backend/agents/site_reality/niche_descriptions.py` — dict
`{niche_preset_id: russian_description}` для 4 текущих пресетов: legal,
manufacturing, wholesale, services (+ accountant если есть). Это конфиг
кампании, живёт в коде, не в `.env`.

## 4. Pain-Mapper v9.8

### 4.1 Bump

`PAIN_MAPPER_VERSION = "v9.8"` в [backend/agents/pain_mapper/prompts.py](../../../backend/agents/pain_mapper/prompts.py).
Записывается в `enrichment.pain_verdict.version` (уже логируется).

### 4.2 Где живёт branch-ветка

**Решение:** branch-логика идёт в **user-промпт** через
`build_user_prompt`, **не** в SYSTEM_PROMPT.

Обоснование: `SYSTEM_PROMPT` — это f-string-константа, вычисляется при
импорте модуля; разветвить его означало бы превратить в функцию и
рефакторить runner. User-промпт уже умеет в условные блоки (паттерн
`niche_block`, `vacancy_hint`).

### 4.3 Чтение данных в `pain_mapper/runner.py`

```python
site_reality = lead.enrichment.get("site_reality") or {}
site_summary = site_reality.get("site_summary")
evidence = site_reality.get("evidence") or []
network_type = site_reality.get("network_type")
branch_of_name = site_reality.get("branch_of_name")
is_branch_office = (network_type == "branch")
```

Никаких новых SQL — всё уже в JSONB.

### 4.4 Новый блок в user-промпте (если `site_summary` непуст)

```
РЕАЛЬНЫЙ БИЗНЕС С САЙТА (используй для адаптации боли под конкретный продукт):
{site_summary}

Цитаты с сайта (можешь использовать максимум одну, ТОЛЬКО если она на 100%
органично ложится в письмо; если сомневаешься — пиши без цитаты):
- "{evidence_1}"
- "{evidence_2}"
```

Блок цитат рендерится только если `evidence` непуст.

### 4.5 Branch-ветка в user-промпте (если `is_branch_office=True`)

Стандартный niche-блок **заменяется** на branch-блок:

```
ЭТО ФИЛИАЛ СЕТИ — НЕ ПИШИ ОБЫЧНЫЙ PITCH.
Компания «{name}» — региональный филиал сети «{branch_of_name}». Решения
по ИИ-автоматизации скорее всего принимаются в головном офисе.

Письмо должно:
- начинаться с признания факта филиала («Знаю, что вы — филиал сети ...»);
- содержать вежливую просьбу переслать письмо коллегам из HQ
  (ИТ-директору или ЛПР по автоматизации);
- НЕ быть полноценным pitch'ем — это мостик к ЛПР, а не продажа.

Не используй стандартный шаблон письма для ниши «{niche}» — он здесь
вторичен. JSON-поле `package` всё равно верни как «{niche}» (это для
внутренней логики).
```

`branch_of_name` может быть пуст — тогда фраза становится «филиал крупной
компании …».

### 4.6 Fail-soft

Если `site_summary` пуст или отсутствует (Reality Check скипнулся, упал,
или kill-switch) — блок «РЕАЛЬНЫЙ БИЗНЕС С САЙТА» **целиком вырезается**
из промпта, Pain-Mapper работает в режиме v9.7 (на ОКВЭД + штат +
digital-следы). Никаких заглушек «нет данных» в промпте — это шум для LLM.

### 4.7 Что НЕ меняется

- `okved_to_package(okved, name, inn=)` — единственный источник истины
  для выбора пакета. `site_reality` влияет на **тон и содержание**
  письма, не на ниши/пакет. Defense-in-depth `_validate_verdict_payload`
  для v9.8 расширять не нужно.
- Версионирование, JSON-схема ответа, поля `is_qualified` / `package` /
  `variants` — без изменений.

## 5. Streamlit Inbox

### 5.1 Карточка лида — блок «Site Reality Check»

Рендерится если `enrichment.site_reality` существует, на всех вкладках:

```
┌─ Site Reality Check ─────────────────────────────────┐
│ Деятельность по сайту:                                │
│ {site_summary}                                        │
│                                                       │
│ 🏢 hq | 🌿 branch of «ФИЕРА» | 🏪 independent         │
│                                                       │
│ Соответствие нише: ✅ matched (0.85)                  │
│   или: ❌ mismatch (0.92) — стадия REALITY_CHECK_FAILED│
│   или: ⚠️ low confidence (0.45) — ручная проверка     │
│                                                       │
│ Цитаты с сайта:  (рендерится только если evidence ≠ []) │
│   • "Юридическое сопровождение бизнеса"               │
│   • "Споры с ФНС, представительство в судах"          │
└──────────────────────────────────────────────────────┘
```

Пустые `evidence` → блок цитат не рендерится вообще (без заглушек).

### 5.2 Новая вкладка `reality_check_failed`

По образцу вкладки `low_contact_quality` из Sprint 14 (тот же layout +
кнопка «Promote»). Используется существующий endpoint `POST
/leads/{inn}/promote` — он уже умеет писать audit в
`enrichment.promotions[]`. Никаких новых API.

### 5.3 Что НЕ меняется

- `LinkColumn` для website — Sprint 15.1.
- Фильтры, сортировки, разделение по регионам — Sprint 14.1 уже сделал.

## 6. Миграция БД

### 6.1 Что в миграции

Один файл `alembic/versions/sprint15_add_reality_check_failed_stage.py`:

```python
def upgrade() -> None:
    # ALTER TYPE ... ADD VALUE требует autocommit в Postgres.
    # Без autocommit_block деплой падает на VPS.
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE lead_stage ADD VALUE 'reality_check_failed'")

def downgrade() -> None:
    # Postgres не умеет DROP VALUE из enum. Откат через пересоздание enum:
    # 1. CREATE TYPE lead_stage_old AS ENUM (без reality_check_failed)
    # 2. ALTER TABLE leads ALTER COLUMN stage TYPE lead_stage_old USING ...
    # 3. DROP TYPE lead_stage; ALTER TYPE lead_stage_old RENAME TO lead_stage
    # Если в БД есть лиды со стадией reality_check_failed — миграция упадёт.
    # Это правильное поведение: перед откатом нужно promote'нуть эти лиды.
    ...
```

### 6.2 Чего нет в миграции

- Новых колонок (всё в JSONB `enrichment`).
- Индексов по JSON-ключам (не фильтруем по `site_reality.*`).
- Backfill'ов (старые лиды без `site_reality` корректно обрабатываются
  по fail-soft).

## 7. Конфиг

Новые переменные в `.env`:

```
SITE_REALITY_ENABLED=true               # kill-switch
SITE_REALITY_CONFIDENCE_THRESHOLD=0.7   # порог для REALITY_CHECK_FAILED
SITE_REALITY_MIN_SUMMARY_LEN=30         # порог пустышки → confidence=0.0
```

Соответствующие поля в `backend/core/settings.py`. По умолчанию все
включено, пороги — числа из секций 2/3.

## 8. Telemetry (`HunterStats`)

Новые счётчики:

| Поле | Когда инкрементируется |
|------|------------------------|
| `site_reality_called` | Был вызов Perplexity (успешный или нет) |
| `site_reality_succeeded` | Получили валидный JSON с `is_matched != None` |
| `site_reality_skipped` | Пропустили: no_website / low_contact_quality / disabled |
| `site_reality_failed` | Технический сбой: perplexity_error / invalid_json |
| `reality_check_failed_count` | Лидов попало в стадию REALITY_CHECK_FAILED |
| `branch_detected_count` | Лидов с `network_type=branch` |
| `low_confidence_count` | Лидов с `confidence < 0.7` при `is_matched=False` |

`_skipped` vs `_failed` — разные природы (норма vs сбой), различать важно
для дашборда.

## 9. Тестирование

### 9.1 Юнит-тесты (без сети)

| Файл | Что покрывает |
|------|---------------|
| `tests/test_site_reality_prompt.py` | Сборка промпта, подстановка niche_description, отсутствие падений |
| `tests/test_site_reality_parser.py` | Чистый JSON / преамбула / невалид / network_type вне enum / confidence вне диапазона / site_summary<30 → confidence=0 |
| `tests/test_final_stage_decision.py` | Все 7 правил из таблицы 2.4, включая `reality_result=None` |
| `tests/test_pain_mapper_v98_branch.py` | При is_branch_office=True branch-блок в user-промпте, niche-блок отсутствует; при False — идентично v9.7 |

### 9.2 Интеграционные тесты (моки Perplexity)

| Файл | Что покрывает |
|------|---------------|
| `tests/test_site_reality_runner.py` | Happy path, 503, timeout, kill-switch — все возвращают корректный `SiteRealityResult` |

### 9.3 Регрессионный тест (отдельный файл)

`tests/test_site_reality_regression.py` с явным комментарием в шапке:

```python
# REGRESSION: ТЕСТ НА СЕМАНТИЧЕСКОЕ СООТВЕТСТВИЕ ОКВЭД 70.22 → НИША LEGAL.
# Защищает от случайной поломки логики «семантика > коды» при изменении
# промпта Reality Check или final_stage_decision. См. Sprint 15 spec §1.
```

Тест с замоканным Perplexity-ответом (`is_matched=True, confidence=0.85`,
ОКВЭД 70.22, niche=legal) → ожидаем стадию `DISCOVERED`, не
`REALITY_CHECK_FAILED`. **Этот тест НЕ удаляется** при будущих рефакторингах.

### 9.4 E2E (живой Perplexity, ручной)

1. **`scripts/dryrun_site_reality.py {INN}`** — без записи в БД, печатает
   `SiteRealityResult`. Тестовые ИНН:
   - ЗДОРОВЫЙ ДОМ-СЕВЕР (ожидаем mismatch — ОКВЭД дерево vs реальная деятельность).
   - АО ФИЕРА / fiera.ru (ожидаем `network_type=branch`).
   - АСОИК (ожидаем hq, is_matched).
   - Компания без сайта (skip_reason="no_website").
   - Компания с мёртвым сайтом (skip_reason="perplexity_error" или confidence=0).

2. **Прод-прогон 20+ лидов** через Hunter UI. Sanity checks:
   - `site_reality_succeeded / site_reality_called` ≥ 80%.
   - `branch_detected_count` ≥ 1 если в batch есть филиалы крупных сетей.
   - `reality_check_failed_count` < 40% (если выше — промпт слишком
     строгий, или база грязная).

## 10. Деплой

По образцу Sprint 14:

1. Локально: миграция → alembic upgrade head → pytest → dry-run на 5 ИНН.
2. На VPS: `alembic upgrade head`, перезапуск backend + streamlit.
3. Если что-то идёт не так — `SITE_REALITY_ENABLED=false` в `/etc/ai-sdr/.env`
   + перезапуск backend; код можно не откатывать.

## 11. Последовательность работ (вход в writing-plans)

Примерные 12 задач в TDD-стиле:

1. Миграция enum `reality_check_failed` (с `autocommit_block`).
2. `SiteRealityResult` dataclass + `to_enrichment_dict()` + юнит-тесты.
3. `niche_descriptions.py` для 4 пресетов.
4. Промпт + парсер ответа (тесты §9.1).
5. `runner.check_site_reality(...)` с fail-soft (тесты §9.2).
6. `final_stage_decision(...)` (тесты §9.1).
7. Регрессионный тест (§9.3).
8. Врезка вызова Reality Check в `hunter/runner.py` + kill-switch.
9. Telemetry-поля в `HunterStats` (с разделением `_skipped` / `_failed`).
10. Pain-Mapper v9.8: bump + site_summary + branch-ветка (тесты §9.1).
11. Streamlit Inbox: блок Site Reality + вкладка `reality_check_failed`.
12. `scripts/dryrun_site_reality.py` + прод-прогон 20+ лидов.

## 12. Открытые вопросы (решённые перед написанием spec)

| # | Вопрос | Решение |
|---|--------|---------|
| 1 | LLM для Reality Check | `perplexity/sonar` через OpenRouter — переиспользуем существующий клиент |
| 2 | Куда класть site_summary | Отдельный блок `enrichment.site_reality`, не в `contact_search` |
| 3 | `reality_check_failed` — стадия или флаг | Отдельная стадия (миграция БД, видно в Inbox) |
| 4 | Что считать несоответствием | Семантическое соответствие сайта **нише пресета**, а не сравнение ОКВЭД-кодов |
| 5 | Где живёт branch-логика в Pain-Mapper | В user-промпте, не в SYSTEM_PROMPT (последний — константа) |
| 6 | Куда врезается kill-switch | На уровне `hunter/runner.py` до вызова `check_site_reality` |
| 7 | Порог sanity-check `reality_check_failed_count` | < 40% (Росстат: ОКВЭД врёт у 30-40% малого бизнеса) |
| 8 | Где хранится golden test | Отдельный файл `tests/test_site_reality_regression.py` с жирным комментарием |
