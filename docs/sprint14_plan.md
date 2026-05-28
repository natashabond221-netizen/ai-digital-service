# Sprint 14 — Hunter Contact-Enrichment: план и статус

> Ветка: `feat/sprint14-contact-enrichment`
> Цель спринта: DaData не отдаёт контакты ~80% времени. Hunter инлайн
> зовёт цепочку обогащения контактов; без email лид НЕ сохраняем
> (DROP / карантин LOW_CONTACT_QUALITY).
>
> Этот файл — источник истины по шагам. Память сессии ненадёжна —
> сверяться отсюда + по git log.

## Цепочка обогащения (реализована)

`DaData emails → 2GIS → hh.ru(website) → Perplexity → http_probe(website)`
- fail-soft (любой источник падает → пишем error, идём дальше)
- short-circuit: как только нашли PERSONAL/EXECUTIVE email — стоп
- Hunter решает: DROP (нет email) / DISCOVERED (хороший) / LOW_CONTACT_QUALITY (info@)

Ключевые файлы:
- `backend/agents/hunter/contact_finder.py` — оркестратор цепочки
- `backend/agents/hunter/email_classifier.py` — классы email (personal/executive/role_cold)
- `backend/sources/two_gis.py` — 2ГИС catalog API
- `backend/sources/llm_contact_search.py` — Perplexity Sonar через OpenRouter
- `backend/agents/hunter/runner.py` — врезка цепочки в Hunter
- `frontend/streamlit_app.py` — UI карантина + метрики

## Статус шагов

| # | Шаг | Статус |
|---|-----|--------|
| 1-8 | email_classifier, 2gis source, perplexity source, contact_finder, миграция low_contact_quality, врезка в Hunter, /promote endpoint | ✅ закоммичено |
| — | Streamlit UI карантина + метрики обогащения + email_classified в enrichment | ✅ закоммичено (84fdeb6) |
| 9 | 2GIS + Perplexity на РЕАЛЬНЫХ API | ✅ закрыт по варианту A (Perplexity OK, 2ГИС выключен до платной подписки) |
| 11 | Срывы прошлой сессии (висящие команды в терминале) | ✅ урок зафиксирован: реальные API только через asyncio.wait_for, без интерактива |
| 12 | Финальный прогон с тестами | ✅ закрыт 2026-05-28 (67 pytest + 2 e2e + 2 фикса) |

## Шаг 9 — детали

### Perplexity (llm_contact_search) — ✅ ПРОВЕРЕНО НА РЕАЛЬНОМ API 2026-05-28
- OpenRouter-ключ: **SET** в `backend/.env`.
- CLI: `python -m backend.sources.llm_contact_search <ИНН>` ТРЕБУЕТ локальный
  Postgres (через _resolve_lead_meta). БД локально отключена → гонять напрямую
  через search_contacts(inn, name, okved) с asyncio.wait_for(timeout=90).
- Прогоны:
  - ИНН 5904370029 (ООО Завод «АСОИК»): found=False, confidence=medium —
    карточка с ИНН есть (ngee.ru), но контактов нет → честный null. ✅
  - ИНН 7733284010 (АО «ГНИВЦ»): found=True, confidence=high,
    website=gnivc.ru, verify_via_url прошёл. ✅
- KNOWN LIMITATION: verify_via_url проверяет ИНН только на verified_via URL,
  но НЕ что возвращаемые website/email принадлежат той же компании. У ГНИВЦ
  verified_via=nalognm.ru, а website=gnivc.ru — разные домены. Для обогащения
  email не критично: website потом прогоняется через http_probe, который тянет
  email с самого сайта. Backlog Sprint 15, если всплывёт ложный контакт.

### 2GIS (two_gis) — ⏸️ ВЫКЛЮЧЕН ДО ПЛАТНОЙ ПОДПИСКИ
- Демо-ключ в `backend/.env` есть (действует до 27.06), но **на бизнес-картах
  он не отдаёт данных**: проверено 2026-05-28 на ГНИВЦ (7733284010) и АСОИК
  (5904370029) — оба `found=False`, ответ пустой.
- Тарифы 2ГИС Менеджера Платформы:
  - Raster Tiles 3 500 ₽/мес — НЕ ПОДХОДИТ (это отрисовка карты, не Places)
  - **«Показать бизнес на карте» 21 700 ₽/мес — НУЖЕН ИМЕННО ЭТОТ** (включает Places API)
  - Routing 28 400 ₽/мес — НЕ ПОДХОДИТ
- РЕШЕНИЕ: до первого контракта 21 700 ₽/мес не платим. Source 2ГИС остаётся
  в коде (с тестами и парсером), но `lookup()` сразу возвращает
  `skipped_no_paid_key`, цепочка идёт дальше на hh.ru→Perplexity→http_probe.
- Когда купим подписку — в `backend/.env`: `TWOGIS_PAID=true`. Ничего больше
  не переписывать.

## Урок про срывы (шаг 11)

Прошлая сессия сорвалась на интерактивных/висящих командах в терминале.
Правило на этот спринт: реальные API гонять ТОЛЬКО короткими изолированными
скриптами с явным таймаутом, не интерактивно, не в фоне без таймаута.

## Шаг 12 — что нашли в e2e (2026-05-28)

Два smoke-прогона цепочки на реальных API — ГНИВЦ (7733284010) и АСОИК
(5904370029). Поведение цепочки корректное (оба → DROP, что и есть цель
спринта), но вылезли два бага в смежных модулях:

### Баг №1 — http_probe вытаскивал «телефоны» +71...
`_normalize_phone` пропускал любые 11-значные строки `7XXX...`, в том числе
ID документов, даты, артикулы. На gnivc.ru поймали 12 фейков.
Фикс: первая цифра кода ABC в РФ ∈ {3-9}; всё с 0/1/2 в начале — мусор.
Коммит 5bf1bf7, +15 тестов в `tests/test_http_probe_phone.py`.

### Баг №2 — Perplexity при found=False с website выбрасывалась
Раньше: `if p.found: ...` — игнорировали website даже если он был.
Реальный кейс ГНИВЦ: модель вернула website=gnivc.ru и phone, но
found=False/confidence=low → теряли валидный сайт.
Фикс: website/phone берём всегда (email — только при found=True, страховка
от тёзок). http_probe потом сам подтвердит сайт.
Коммит 7b0745b. Заодно:
- `_inn_on_page` стал толерантен к разделителям (пробелы, тире, &nbsp;)
  и закрыл тихий substring-баг (ИНН не должен матчиться внутри ОГРН).
- `verify_via_url` получил браузерный User-Agent + Accept-Language.
- +5 тестов в `tests/test_llm_contact_verify.py`, +1 в `tests/test_contact_finder.py`.

## Backlog Sprint 15 (известные ограничения)

1. **verify_via_url против анти-бот защиты крупных сайтов.**
   gnivc.ru отдаёт 403 даже с браузерными заголовками. Это означает, что
   verify_via_url на госкомпаниях/банках почти всегда вернёт False — но
   это OK для нашего email-only кейса: contact_finder берёт website даже
   при низком confidence, http_probe сам отфильтрует мусор. Фикс «по уму»
   потребует headless-браузер (Playwright) — отложено до первого контракта,
   когда появится бюджет на инфраструктуру.

2. **2ГИС подписка 21 700 ₽/мес — после первого контракта.**

3. **verified_via ≠ website domain.** Perplexity может вернуть верифицированный
   ИНН с одного источника (rusprofile, sbis), а website компании — с другого.
   Сейчас не критично, но если всплывёт ложный контакт — добавить проверку
   совпадения доменов.
