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
| 12 | Финальный прогон с тестами | ⬜ следующий шаг |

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
