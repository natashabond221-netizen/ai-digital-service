seedance15pro.mp4# Firecrawl-обогащение Pre-Researcher — дизайн

**Дата:** 2026-07-14
**Статус:** дизайн одобрен, реализация не начата
**Область:** Шаг 1 из плана внедрения Firecrawl (обогащение сайта лида). Поиск лидов по форумам через Hunter — отдельный будущий дизайн (Шаг 2).

## Ограничения сессии

- **Не коммитить.** Параллельно в дереве `main` работает агент контент-фабрики (незакоммиченные `docs/.../voiceover-subtitles-*`). Реализация — только через **отдельный worktree + ветка от main**, коммит делает Михаил.
- Этот дизайн-документ — новый файл, чужую работу не задевает.

## Проблема

Текущий источник `backend/sources/http_probe.py` — дешёвый и быстрый, но не рендерит
JavaScript. На современных сайтах SMB (Tilda, Bitrix, React) он часто видит пустую
страницу: ни телефона, ни почты, ни текста. Pain-Mapper и Briefer в таких случаях
работают с бедным контекстом.

Firecrawl (`firecrawl.dev`) рендерит страницу как браузер и умеет Extract-режим —
вытаскивает поля по JSON-схеме через LLM. Задача: подключить его как **платную
подстраховку** там, где `http_probe` спасовал, не сжигая кредиты.

## Решение (одобренные развилки)

| Развилка                | Выбор                                                                                                                                       |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------ |
| Точка входа           | Researcher (обогащение сайта лида); Hunter — позже                                                                      |
| Стратегия вызова | **Вариант А — подстраховка (fallback):** Firecrawl только когда `http_probe` вернул пустоту |
| Формат данных       | **Extract → JSON** (структура сразу, не сырой Markdown)                                                              |
| Хранение                | `enrichment["firecrawl"]`; `features`/`score` не трогаем в v1                                                                    |
| Реализация            | Прямой Python SDK-источник (не MCP — батч-пайплайн, нужен контроль кредитов/fail-soft)         |
| Предохранитель    | Флаг`FIRECRAWL_ENABLED` + лимит `FIRECRAWL_MAX_CALLS_PER_RUN` на прогон                                                     |

MCP-путь осознанно отклонён: MCP уместен для интерактивного агента-в-рантайме, а
Researcher — детерминированный async-батч по сотне лидов, где нужен жёсткий контроль
кредитов, лимитов и fail-soft. Прямой SDK-источник даёт это чище. CLAUDE.md допускает
здравый смысл при простых задачах.

## Архитектура

### Поток на один лид (изменение выделено)

```
параллельно:
  http_probe(website)      → digital-следы
  yandex_maps / hh_ru / tenchat
↓
[НОВОЕ] если http_probe.is_empty И website задан
        И FIRECRAWL_ENABLED И лимит-прогона не исчерпан:
      firecrawl_extract(website) → JSON {contacts, services, pain_hints, tech_stack}
↓
cross_validation
↓
merge features (без изменений — Firecrawl НЕ трогает score в v1)
↓
UPDATE leads SET enrichment += {firecrawl: {...}}, ...
```

`http_probe.is_empty` — явный предикат: нет ни телефона, ни почты, ни значимого
текста (точный порог добить в плане реализации). Firecrawl зовётся только при
непустом `website`.

### Модуль-источник `backend/sources/firecrawl_extract.py`

По образцу `http_probe.py`: одна async-функция, fail-soft, ничего не знает про Lead/БД/скоринг.

```python
@dataclass
class FirecrawlResult:
    contacts: dict          # {emails: [...], phones: [...], messengers: [...]}
    services: list[str]     # что компания предлагает (для Pain-Mapper)
    pain_hints: list[str]   # намёки на боль: "нет онлайн-записи", "устаревший сайт"
    tech_stack: list[str]   # Tilda / Bitrix / CRM-следы
    raw_markdown: str       # сырой текст-подстраховка, если Extract беден
    source_url: str
    error: str | None = None

async def firecrawl_extract(url: str) -> FirecrawlResult | None:
    """Extract-режим Firecrawl по сайту лида. Fail-soft: любая ошибка → None."""
```

**Границы модуля:**

- *Что делает:* URL → `FirecrawlResult` или `None`.
- *Как используется:* `await firecrawl_extract(url)`.
- *От чего зависит:* `firecrawl-py` SDK + `FIRECRAWL_API_KEY` (через `settings`, не из env напрямую).

**Принципы:**

- Fail-soft: нет ключа / таймаут / 4xx-5xx / пустой ответ → `logger.warning` + `None`.
  Researcher реагирует как на упавший `http_probe`.
- Extract-схема передаётся как JSON Schema — Firecrawl вытаскивает поля LLM-ом, мы не парсим регэкспами.
- Async с таймаутом — один медленный сайт не подвешивает батч.
- Типизация + Google-style docstring.

### Предохранители (в Researcher, не в модуле)

1. **`FIRECRAWL_ENABLED`** (`.env`, дефолт `false`). Выключен → Firecrawl не зовётся,
   поведение как сегодня. Полный откат без выката кода. Паттерн как у `WHISPER_ENABLED`.
2. **`FIRECRAWL_MAX_CALLS_PER_RUN`** (`.env`, дефолт `20`). Счётчик в памяти процесса
   на один прогон Researcher. Потолок достигнут → остальные лиды идут без Firecrawl,
   в лог `firecrawl budget exhausted: N/N`.

Исчерпание лимита или выключенный флаг ведут себя идентично «Firecrawl вернул None» —
единый безопасный путь, без новых веток обработки ошибок.

**Вне scope v1 (YAGNI):** учёт остатка кредитов аккаунта в БД, запрос баланса у API,
Crawl/Map целых сайтов.

## Хранение данных

- `enrichment["firecrawl"] = {contacts, services, pain_hints, tech_stack, fetched_at}`.
- `features` и `score` не трогаются (влияние на скоринг — отдельный будущий шаг).
- Ошибка/None → ключа `firecrawl` нет (или `{error: ...}`), как у прочих источников.
- Pain-Mapper/Briefer читают `enrichment["firecrawl"]` как доп-контекст — потребление
  в этом дизайне не меняем, только кладём данные.

## Тестирование (TDD)

Реальный SDK не дёргаем — только моки (не тратим кредиты, не ходим в сеть).

1. `firecrawl_extract` → корректный `FirecrawlResult` на замоканный успешный ответ SDK.
2. Fail-soft: SDK кидает исключение / таймаут / нет ключа → `None`, Researcher не падает.
3. Researcher зовёт Firecrawl только при `http_probe` пустой + флаг включён + лимит не исчерпан.
4. Лимит на прогон: N+1-й лид не вызывает Firecrawl.
5. Флаг выключен → Firecrawl не зовётся вообще.
6. **Firecrawl-контакты попадают в `final_phone`/`final_email`, когда `http_probe` пуст**
   (проверка сквозного пути обогащения из п.7 списка требований — что данные Firecrawl
   реально доходят до финальных контактных полей лида, а не остаются мёртвым грузом в `enrichment`).
7. **Гонка счётчика при concurrency>1:** 25 лидов, `FIRECRAWL_MAX_CALLS_PER_RUN=20`,
   Researcher с параллелизмом >1 → **ровно 20** вызовов Firecrawl, не больше
   (счётчик потокобезопасен под `asyncio.gather`; проверка п.4 в условиях гонки).

## Вне области этого дизайна

- Поиск новых лидов по форумам/каталогам через Hunter (Шаг 2, отдельный дизайн).
- Влияние Firecrawl-данных на скоринг (`features`/`score`).
- MCP-обёртка Firecrawl.
- Учёт кредитов в БД.
- Скрейп соцсетей под логином (TenChat/VK/Instagram) — серая зона, отсекается по
  принципу «не работать с серыми зонами».

## Обязательные пункты для агента-реализатора (передать в план)

### Сверка реального SDK ДО написания тестов (иначе моки разойдутся с реальностью)

Перед написанием любых моков — уточнить в плане актуальное имя пакета/класса и сигнатуру
Extract-метода на текущей версии SDK: пакет `firecrawl-py`, класс исторически `FirecrawlApp`
(проверить, не переименован ли), метод Extract и форму его ответа. Моки строить строго под
реальную сигнатуру. **Грабли уже были с KIE-контрактами** — см. память
`project_b2a_kie_contracts_verified` (моки под воображаемый контракт → расхождение с боевым API).

### JSON Schema для Extract (зафиксировано дословно)

Передаётся в Firecrawl как схема извлечения. Фиксируется здесь, чтобы LLM-извлечение
не разъезжалось между прогонами:

```json
{
  "type": "object",
  "properties": {
    "contacts": {
      "type": "object",
      "properties": {
        "emails":     { "type": "array", "items": { "type": "string" } },
        "phones":     { "type": "array", "items": { "type": "string" } },
        "messengers": { "type": "array", "items": { "type": "string" } }
      }
    },
    "services":   { "type": "array", "items": { "type": "string" } },
    "pain_hints": { "type": "array", "items": { "type": "string" } },
    "tech_stack": { "type": "array", "items": { "type": "string" } }
  }
}
```

### `.env.example`

Добавить три переменные с дефолтами и комментарием, в стиле остального `settings`:

```
# Firecrawl (обогащение сайта лида в Researcher, fallback к http_probe)
FIRECRAWL_ENABLED=false            # мастер-выключатель фичи
FIRECRAWL_API_KEY=                 # ключ fc-..., только здесь, не в коде
FIRECRAWL_MAX_CALLS_PER_RUN=20     # потолок вызовов на один прогон Researcher
```

## Открытые вопросы для плана реализации

- Точный порог `http_probe.is_empty`.
- Значение таймаута на один вызов Firecrawl.
- Формат `fetched_at` и совместимость с существующей структурой `enrichment`.
- Механизм потокобезопасного счётчика вызовов под `asyncio.gather` (для тест-сценария 7).
