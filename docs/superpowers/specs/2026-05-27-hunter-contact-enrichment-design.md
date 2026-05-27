# Sprint 14 — Hunter Contact Enrichment (поиск email + email-quality scoring)

**Дата:** 2026-05-27
**Статус:** утверждён к реализации
**Скоуп:** только Hunter (выборка по DaData). AKAR/ПермТПП-импортёры НЕ трогаем.

## Проблема

Hunter сохраняет в БД лидов из DaData даже без email — воронка засоряется
пустышками, outreach их пропускает уже на своей стороне. Вторая беда: даже когда
email есть, это часто `info@`/`contact@` — общий ящик «приёмной», который читает
секретарь или никто. Мы не различаем `ivanov@` (личный) и `info@` (мусорный).

Контекст метрик: на 2026-05-27 отправлено 14 писем, 5 открыто (~36% open), 0 кликов.
Данных мало для выводов, но 0 кликов + интуиция о «приёмной» → нужен email-quality
scoring, а не просто больше каналов.

## Цели

1. Не пускать в БД лидов без email вообще (жёсткий DROP + телеметрия причин).
2. Hunter сам ищет website и email по цепочке каналов (DaData → 2ГИС → hh.ru →
   Perplexity → http_probe), бесплатные первыми, платный последним.
3. Классифицировать найденные email по качеству; мусорный `info@` → карантин
   (новая стадия `LOW_CONTACT_QUALITY`), а не автоотправка.
4. Видеть в UI причины пропуска, источники email и карантин.

## Решённые альтернативы

- **Yandex Search API** — отвергнут: подписка ~250k/год, неоправданно для соло.
- **2ГИС DataAPI Plus (платный)** — отвергнут: от 30k/мес. Используем публичный
  catalog API без ключа подписки.
- **LLM-угадывание `info@<domain>`** — отвергнуто: bounces, ломает check_domain_health.
- **Phone-only лиды** — отвергнуто: нет email = не сохраняем (телефон не спасает).
- **Telegram-масс-проверка по номеру** — отложено: риск бана аккаунта + плохой
  open rate в «Запросах».
- **WhatsApp Business API** — отложено: возня с одобрением шаблонов Meta.
- **Вариант B (отдельный агент email-enricher + стадия PRE_DISCOVERED)** —
  отвергнут: лишняя миграция + лиды зависают в полу-состоянии.

## Архитектура

### Data Model

Новая стадия `LeadStage.LOW_CONTACT_QUALITY = "low_contact_quality"` — «лид найден,
но единственный email мусорный (info@/contact@), автоотправка не нужна».

Миграция Alembic: добавить значение в Postgres enum `lead_stage`. Новых колонок нет.

Вся история поиска контактов ложится в существующий `enrichment` JSONB, новый блок:

```json
{
  "contact_search": {
    "email_classified": {
      "personal": [...], "executive": [...], "role_warm": [...], "role_cold": [...]
    },
    "chosen_email_class": "personal|executive|role_warm|role_cold",
    "chosen_email_score": 100,
    "is_public_provider": false,
    "sources_tried": ["dadata", "2gis", "hh_ru", "perplexity", "http_probe"],
    "sources_results": {
      "dadata":     {"website": null, "email": null},
      "2gis":       {"website": "https://...", "email": "ivanov@x.ru", "phone": "..."},
      "hh_ru":      {"website": null},
      "perplexity": {"skipped": true, "reason": "found_via_2gis"},
      "http_probe": {"emails": [...], "phones": [...]}
    }
  }
}
```

### Новые/изменённые модули

```
backend/sources/
  two_gis.py              НОВОЕ: парсер публичного 2ГИС catalog API
  llm_contact_search.py   ЕСТЬ: добавить валидацию verified_via + дневной лимит
  http_probe.py           ПРАВКА: уже извлекает emails; классификацию выносим отдельно

backend/agents/hunter/
  contact_finder.py       НОВОЕ: оркестратор цепочки поиска (без БД, принимает dict → ContactSearchResult)
  email_classifier.py     НОВОЕ: чистая функция классификации email
  runner.py               ПРАВКА: после ICP-фильтра зовём contact_finder перед upsert

backend/db/models.py      ПРАВКА: + LeadStage.LOW_CONTACT_QUALITY
alembic/versions/...      НОВОЕ: миграция enum
backend/api/leads.py      ПРАВКА: + POST /api/leads/{inn}/promote
```

### Поток (Hunter runner)

```
для каждого ИНН из DaData:
  lead_dict = _from_dadata_party(...)
  decision = icp_filter.check(lead_dict)
  if not decision.passed: upsert → REJECTED_BY_ICP; continue

  contact_result = await contact_finder.find_contacts(inn, name, okved,
                                                       region_kladr, website, emails_raw)

  if contact_result.chosen_email is None:
      stats.no_email_skipped++; stats.no_email_reasons[reason]++; continue  # DROP, не в БД

  target_stage = LOW_CONTACT_QUALITY if contact_result.is_low_quality else DISCOVERED
  lead_dict.website/email/phone = из contact_result (с приоритетом найденного)
  _upsert_lead(..., target_stage=target_stage, contact_search_blob=...)
```

### Цепочка contact_finder (строго последовательно, fail-soft, short-circuit)

```
есть email от DaData? → классифицируем
2gis.lookup(inn, name, region)        # бесплатно, главный канал для регионов
hh_ru.find_employer_site(name)        # бесплатно, есть
perplexity.search_contacts(inn,...)   # ~$0.01/лид, только если выше пусто
http_probe(website) если website нашёлся
→ email_classifier.classify_all(все emails) → chosen_email + class + score
```

Short-circuit: как только нашли personal/executive — остальные каналы пропускаем.
Между лидами concurrency=4, но Semaphore на каждый source отдельно (4 лида ≠ 4 RPS в 2ГИС).
Внутри лида цепочка последовательная (каждый канал зависит от website предыдущего).

## Email-Classifier (правила)

| Класс | Score | Паттерн локальной части |
|---|---|---|
| personal | 100 | имя/фамилия: `^[a-z]+\.?_?[a-z]*$`, не в стоп-словах, ≥1 буква. `petrov`, `s.ivanov`, `ivanov_s` |
| executive | 80 | `ceo`,`director`,`gendir`,`gd`,`founder`,`owner`,`boss`,`head`,`rukovoditel`,`dir` |
| role_warm | 50 | `sales`,`partners`,`partner`,`business`,`b2b`,`manager`,`office`,`clients`,`client`,`dogovor` |
| role_cold | 20 | `info`,`mail`,`contact(s)`,`hello`,`feedback`,`support`,`help`,`welcome`,`secretary`,`reception` |
| noreply | 0 (отбросить) | `noreply`,`no-reply`,`donotreply`,`notification(s)`,`news`,`newsletter`,`auto`,`robot` |

Флаг `is_public_provider`: true для `gmail.com`,`yandex.ru`,`ya.ru`,`mail.ru`,`bk.ru`,
`inbox.ru`,`list.ru`,`rambler.ru`,`outlook.com`,`hotmail.com`. Не понижает score, но
помечается отдельно.

Выбор chosen_email: собрать все email со всех каналов → дедуп → классифицировать →
отбросить noreply → сортировать по score↓ (при равенстве is_public_provider=false выше) →
первый = chosen.

Edge cases: `ivanov_sales@` → personal (приоритет имени); 1-2 символа в локалке → role_cold;
цифры в начале → role_cold; кириллические email игнорируем.

Решение по стадии:
```
chosen_email is None                          → DROP
class in (personal, executive)                → DISCOVERED
class == role_warm                            → DISCOVERED (логируем «приёмная»)
class == role_cold                            → LOW_CONTACT_QUALITY
is_public_provider И class < executive        → LOW_CONTACT_QUALITY
```

## 2ГИС-парсер

Публичный JSON-API фронта 2ГИС (без подписки):
```
GET https://catalog.api.2gis.com/3.0/items
   ?q=<inn|name>&key=<public_key>&fields=items.contact_groups,items.org,items.point,items.address_name&page_size=5
```
Ключ — публичный из их JS-bundle, ротируется раз в несколько месяцев. Хардкод +
override `TWO_GIS_KEY` в .env. При 401/403 → лог «ключ протух» + fail-soft.

Цепочка поиска: по ИНН → по name+region_id (статичная KLADR→region_id таблица:
Москва=32, Пермь=38, Свердловская=54). Берём карточку только при совпадении `org.inn`
с нашим ИНН (защита от тёзок). Из `contact_groups[].contacts[]` тянем phone/email/
website/social, из `org` — name/inn/director.

Анти-бан: 1 RPS (Semaphore+sleep), User-Agent ротация по hash(inn), 429 → backoff
1→2→4с (3 попытки) → fail-soft, 403 → пометка `2gis_blocked` + дальше по цепочке.

Интерфейс:
```python
@dataclass
class TwoGisResult:
    fetched_at: str
    found: bool = False
    inn_verified: bool = False
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    director_name: str | None = None
    rubrics: list[str] = field(default_factory=list)
    error: str | None = None

async def lookup(inn: str, name: str, region_kladr: str | None = None) -> TwoGisResult: ...
```

Socials сохраняем в результат, но в outreach НЕ пишем (backlog Sprint 15). Отзывы/
рейтинги/часы/фото не парсим.

## Perplexity Sonar

Код `llm_contact_search.py` почти готов (модель perplexity/sonar через OpenRouter,
~$1/100 лидов, защита от тёзок через требование совпадения ИНН на источнике). Правки:

1. **Валидация verified_via**: после ответа делаем 1 HTTP GET на verified_via URL,
   ищем ИНН буквальным substring. Нет ИНН на странице → понижаем confidence до low,
   found=False (страховка от «зайцев»/выдуманных email).
2. **Интеграция в contact_finder**: вызываем только если DaData/2ГИС/hh.ru не дали
   website, ИЛИ website есть но http_probe не нашёл email.
3. **Дневной лимит** `PERPLEXITY_DAILY_LIMIT=500` (.env), счётчик персистентный,
   при превышении fail-soft. Полный ContactSearchResult → enrichment.contact_search.

## Hunter Runner — изменения

`_upsert_lead`: новый параметр `target_stage` (default DISCOVERED) и `contact_search_blob`
(пишется в enrichment["contact_search"] через jsonb_set, не перетирая остальные ключи).
Защита воронки сохраняется: stage не понижается ниже уже достигнутого (паттерн Sprint 13).

`HunterStats` новые поля:
```python
no_email_skipped: int = 0
no_email_reasons: dict[str,int]   # no_website, probe_failed, no_emails_on_site,
                                  # perplexity_no_match, 2gis_no_match, all_channels_dry
low_contact_quality: int = 0
email_sources: dict[str,int]      # dadata, 2gis, perplexity, http_probe
contact_search_total_ms: int = 0
perplexity_calls: int = 0
```

## UI и outreach

**Streamlit Inbox**: новый фильтр-чип `Low Contact ⚠️`. На карточке карантинного лида —
бейдж, подпись `class · source · is_public_provider`, развёрнутый список всех email-
кандидатов, кнопки «Подтвердить → DISCOVERED», «Сменить email», «Отбросить».

**Streamlit Hunter-таб**: в job result — no_email_skipped с разбивкой по причинам,
low_contact_quality count, топ источников email.

**Outreach**: LOW_CONTACT_QUALITY просто не входит в список валидных стадий выборки
run_pending — защита на уровне SELECT, не внутри send. Briefer/Pain-Mapper/SoW
триггерятся от DISCOVERED и выше — карантин не подхватывают.

**API**: `POST /api/leads/{inn}/promote` body `{to_stage, chosen_email?}`. Принимает
только LOW_CONTACT_QUALITY → DISCOVERED|REJECTED_BY_ICP. Если chosen_email указан —
валидирует, что он есть в enrichment.contact_search.email_classified, обновляет
Lead.email. Логирует подтверждение для аудита.

## Без изменений

AKAR-импортёр, ПермТПП-импортёр, Researcher, Pain-Mapper, Briefer, SoW-Architect.
ПермТПП email-scoring — отдельным проходом в Sprint 15.

## Тестирование

- email_classifier: словарные кейсы на все классы + edge cases (чистая функция).
- two_gis: парсинг фикстуры JSON + проверка ИНН-совпадения (positive + тёзка).
  Реальный API — manual CLI на 3-5 ИНН, не в CI.
- llm_contact_search: `_verify_inn_on_page` (страница с ИНН и без), парсинг ответа
  (markdown/чистый/мусор). Реальный OpenRouter — manual CLI при пользователе (деньги).
- contact_finder: 8 сценариев с mock'ами источников.
- _upsert_lead: target_stage=LOW_CONTACT_QUALITY + защита воронки.
- Hunter-run integration: 3 фейковых лида через моки.
- promote endpoint: LOW_CONTACT_QUALITY → DISCOVERED, обновление email, появление
  в outreach-выборке.

## Критерии готовности

1. Миграция применена, enum содержит low_contact_quality.
2. Hunter-run на свердловской выборке: лиды без email не в БД, info@-лиды в карантине,
   живые email в DISCOVERED.
3. UI показывает карантин + причины пропуска.
4. promote endpoint переводит лид в работу.
5. Все unit/integration тесты зелёные.
6. Manual CLI 2ГИС и Perplexity на 3-5 реальных ИНН отработали.
