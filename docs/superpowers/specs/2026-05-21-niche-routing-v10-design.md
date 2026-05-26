# Niche Routing v10 — keyword fallback + Авто-Бухгалтер + telemetry

**Дата:** 2026-05-21
**Автор:** Михаил Горбунов (с Claude)
**Статус:** Approved — переход к плану реализации
**Предыдущая версия логики:** v9.7 (см. memory `feedback_pain_mapper_v97_all_niches.md`)
**Связанная память:** `feedback_pain_mapper_niche_okved.md`, `project_perm_pilot_5_sent_20260521.md`

---

## 1. Проблема

`okved_to_package` в текущей версии (v9.7) — детерминированный маппинг ОКВЭД → пакет.
Проблемы, обнаруженные при анализе 39 пермских лидов:

1. **Код 70.22 — «ловушка»**: ставится и юр-консалтингам (ТЕХНОПРОФ), и
   управляющим компаниям промышленных холдингов (УРАЛКАЛИЙ-ИНВЕСТ).
   Письмо «AI готовит договоры из шаблонов» для УК холдинга — мимо.
2. **Код 69.20.2 (бух для физлиц)** — попадает в Авто-Юрист, но у бухов
   физлиц нет договоров, у них декларации/3-НДФЛ/ИП-отчётность.
3. **ОКВЭДы вне таблицы** (73.11 реклама, 62.01 разработка ПО и т.д.)
   уходят в Авто-Сервис без попытки понять профиль по названию.
4. **Нет видимости** — какие коды приходят, какие падают в fallback,
   какие keyword'ы срабатывают. Дообучать таблицу не на чем.

## 2. Цели

- Исправить routing для 70.22 (УРАЛКАЛИЙ-ИНВЕСТ → fallback, ТЕХНОПРОФ → legal).
- Добавить отдельную нишу для бухгалтеров физлиц (Авто-Бухгалтер).
- Добавить keyword-эвристику для ОКВЭДов вне таблицы (защита перед
  fallback'ом, без переопределения уже покрытых классов).
- Логировать все routing-решения в БД для последующего анализа.

## 3. Дизайн

### 3.1. Иерархия `okved_to_package` (после правки)

```
Input: okved_main (str|None), name (str|None)
─────────────────────────────────────────────────
Step 1 — EXACT (точечные правила, проверяются ПЕРВЫМИ):
   70.22 + name содержит ИНВЕСТ/ХОЛДИНГ/УК/КАПИТАЛ/ГРУПП/МЕНЕДЖМЕНТ
                                            → Авто-Сервис (path=exact_70_22_holding)
   70.22 (без стоп-слов)                    → Авто-Юрист  (path=exact_70_22_legal)
   69.20.2                                  → Авто-Бухгалтер (path=exact_69_20_2)

Step 2 — CLASS (по двузначному классу до точки):
   69                            → Авто-Юрист     (path=class)
   16,25,27,28,29,30,31          → Авто-Пилорама  (path=class)
   46                            → Авто-Сейлз     (path=class)

Step 3 — KEYWORD по name (только если шаги 1-2 не сработали):
   «завод», «производство», «комбинат», «фабрика», «лпк», «мпк»
                                 → Авто-Пилорама  (path=keyword)
   «опт», «трейд», «снабжение», «торговая», «снаб»
                                 → Авто-Сейлз     (path=keyword)
   «юрист», «юр.», «юрбюро», «юридическ», «адвокат», «право»
                                 → Авто-Юрист     (path=keyword)
   «бухгалтер», «бухучёт», «бухучет», «налог»
                                 → Авто-Бухгалтер (path=keyword)

Step 4 — FALLBACK → Авто-Сервис  (path=fallback)
```

**Принцип:** KEYWORD-логика **дополняет** таблицу, но **не переопределяет** её.
ОКВЭД 28.41.1 с названием «ООО ЮРИСТ-СТАНКОПРОМ» останется в Авто-Пилораме
(шаг 2 закрывает раньше keyword-логики).

**Сравнение регистронезависимое**, по `name.casefold()` и подстроке (`in`).
Не regex, чтобы было легко читать и тестировать.

### 3.2. Авто-Бухгалтер — новый пакет №5

Регистрируется в `prompts.py` во всех 4 словарях, как у других пакетов:

- **NICHE_INTRO**: «я помогаю бухгалтерам и налоговым консультантам внедрять
  AI-ассистентов для работы с клиентами и отчётностью»
- **NICHE_PAIN_HINT**: «у бухгалтеров и налоговых консультантов основная
  нагрузка — это собрать первичку у клиента и не пропустить срок сдачи
  отчёта: полдня в неделю уходит на напоминания в WhatsApp каждому клиенту
  в отдельности, а один пропущенный срок — это штраф клиенту и риск его
  потерять»
- **NICHE_PRODUCT_DESC**: «мы внедряем AI-ассистента, который сам напоминает
  клиентам про сроки, собирает у них первичку через бот и складывает в одну
  папку — чтобы вы не были диспетчером, а занимались собственно бухгалтерией»
- **PACKAGE_TO_TYPE**: `"accountant"`

В `runner.py` `VALID_PACKAGES` пополняется значением `"Авто-Бухгалтер"`.

**Сознательно НЕ делаем в этом коммите:**

- Tilda-страницу `/audit?type=accountant` — пока ни один лид не получил
  pitch с этим пакетом, страница не нужна. Создадим, когда дойдёт до
  первой отправки.
- `NICHE_QUESTIONS["accountant"]` для Briefer-скоринга — анкеты нет,
  скоринг бессмысленен. Заглушка-комментарий «TODO: добавить, когда
  поднимем Tilda-блок» — допускается.

### 3.3. Telemetry — таблица `niche_routing_decisions`

**Схема (Alembic-миграция):**

```sql
CREATE TABLE niche_routing_decisions (
  id              SERIAL PRIMARY KEY,
  inn             VARCHAR(20) NOT NULL,
  okved_main      VARCHAR(20),
  company_name    TEXT,
  chosen_package  VARCHAR(50) NOT NULL,
  routing_path    VARCHAR(50) NOT NULL,  -- exact_70_22_legal | exact_70_22_holding | exact_69_20_2 | class | keyword | fallback
  keyword_matched VARCHAR(50),
  created_at      TIMESTAMPTZ DEFAULT NOW() NOT NULL
);
CREATE INDEX ix_niche_routing_inn ON niche_routing_decisions(inn);
CREATE INDEX ix_niche_routing_path ON niche_routing_decisions(routing_path);
CREATE INDEX ix_niche_routing_created_at ON niche_routing_decisions(created_at);
```

**Значения `routing_path`** (строго один из):
`exact_70_22_legal`, `exact_70_22_holding`, `exact_69_20_2`,
`class`, `keyword`, `fallback`.

**Где пишем:** обёртка `okved_to_package(okved, name, inn=None)` после
чистого `_classify(okved, name)`. Если `inn=None` — это вызов из self-test
или другой контекст, запись пропускаем (защита от мусора в проде).

**Ошибки записи в БД** не должны ронять Pain-Mapper: `try/except` вокруг
SQL-insert, error → `logger.error(...)`, функция возвращает классификацию
независимо от успеха записи.

### 3.4. Admin endpoint — `GET /admin/routing-stats`

Возвращает JSON:

```json
{
  "by_path": {
    "exact_70_22_legal": 1,
    "exact_70_22_holding": 1,
    "class": 35,
    "keyword": 0,
    "fallback": 2
  },
  "by_package": {
    "Авто-Юрист": 10,
    "Авто-Пилорама": 17,
    "Авто-Сейлз": 9,
    "Авто-Бухгалтер": 2,
    "Авто-Сервис": 1
  },
  "keywords_used": {"завод": 0, "опт": 0, ...},
  "recent_fallbacks": [
    {"inn":"…","okved_main":"73.11","company_name":"ООО РЕКЛАМА-ПЛЮС","created_at":"…"},
    …
  ]
}
```

`recent_fallbacks` — последние 50 записей с `routing_path = 'fallback'`,
чтобы видеть, какие ОКВЭДы вылезают за таблицу.

Защита: тот же `basic-auth`, что и у Streamlit (см. memory `project_sprint75_done_20260519.md`).

### 3.5. Self-test и pytest

`_self_test_okved_to_package` в `prompts.py:__main__` расширяется
кейсами (см. чёрновик в брейнсторме). Дополнительно — нормальный
pytest `tests/test_pain_mapper_routing.py` со всеми кейсами, чтобы он
прогонялся в CI и блокировал релиз при регрессе.

Особо важные «защитные» кейсы:

- `("28.41.1", "ООО ЮРИСТ-СТАНКОПРОМ")` → `Авто-Пилорама`
  (CLASS бьёт KEYWORD)
- `("70.22", "ООО АЛЬФА-ХОЛДИНГ")` → `Авто-Сервис`
  (стоп-слово в name)
- `("70.22", "ООО ДПО УЦ ТЕХНОПРОФ")` → `Авто-Юрист`
  (нет стоп-слов)

### 3.6. Что НЕ затрагивается

- Уже отправленные pitch'и (ТЕХНОПРОФ, АСОИК, ЦНП, ИНКОРС, АНБ, БК) —
  у них в БД лежит сгенерированный текст, его не перегенерируем.
- УРАЛКАЛИЙ-ИНВЕСТ в стадии `discovered`, pitch ещё не генерили — при
  следующей генерации (ручной кнопкой или batch'ем) получит новое
  решение из routing'а.
- Briefer-скоринг 4 ниш (manufacturing/legal/wholesale/services) —
  логика остаётся; accountant как ниша «висит» без скоринга.
- Tilda — без правок.

## 4. Изменения по файлам

| Файл | Что меняем |
|---|---|
| `backend/agents/pain_mapper/prompts.py` | `_classify(okved, name)` (pure) + `okved_to_package(okved, name, inn=None)` (обёртка с записью); добавить KEYWORD-таблицы и `Авто-Бухгалтер` в 4 словаря; расширить self-test |
| `backend/agents/pain_mapper/runner.py` | `VALID_PACKAGES` += `"Авто-Бухгалтер"`; `_validate_verdict_payload` — пробросить `name` в `okved_to_package` (сейчас передаётся только ОКВЭД) |
| `backend/db/models.py` (или `models/lead.py` — найти по факту) | Новая SQLAlchemy-модель `NicheRoutingDecision` |
| `alembic/versions/<new_revision>_niche_routing_decisions.py` | Миграция создаёт таблицу + индексы |
| `backend/api/admin.py` (или создать) | `GET /admin/routing-stats` |
| `tests/test_pain_mapper_routing.py` | Юнит-тесты на `_classify` (≥10 кейсов) |

## 5. Acceptance Criteria

- [ ] Self-test `python -m backend.agents.pain_mapper.prompts` проходит со всеми новыми кейсами.
- [ ] `pytest tests/test_pain_mapper_routing.py` — зелёный.
- [ ] `alembic upgrade head` на проде проходит без ошибок.
- [ ] УРАЛКАЛИЙ-ИНВЕСТ при ручной генерации pitch'а получает `chosen_package = "Авто-Сервис"` (письмо про админа/репутацию, не про договоры).
- [ ] ИП Лопатина при ручной генерации получает `chosen_package = "Авто-Бухгалтер"` с текстом про первичку и сроки.
- [ ] `GET /admin/routing-stats` отдаёт JSON по схеме из §3.4, защищён basic-auth.
- [ ] В таблице `niche_routing_decisions` появляются записи при каждой генерации pitch'а.
- [ ] Уже отправленные pitch'и (ТЕХНОПРОФ, АСОИК и др.) не меняются.

## 6. Roll-out

1. Локально: миграция + self-test + pytest.
2. Streamlit-кнопка «Сгенерировать pitch» на УРАЛКАЛИЙ-ИНВЕСТ — проверить новое письмо.
3. Streamlit-кнопка на ИП Лопатина — проверить Авто-Бухгалтер.
4. Деплой на VPS: `git push` → `ssh aidigitalservice` → `cd /opt/ai-sdr && docker compose pull && docker compose up -d` + `docker compose exec backend alembic upgrade head`.
5. Проверить `GET https://api.aidigitalservice.ru/admin/routing-stats` (с basic-auth) — должны быть пустые by_path / 0 keywords.
6. Запустить batch на оставшиеся 32 пермских `discovered`-лида (см. memory `project_next_session_briefing.md`).
7. Через сутки — посмотреть `routing-stats`, обновить таблицу keyword'ов если найдём паразитов.

## 7. Откат

- `alembic downgrade -1` — удаляет таблицу, безопасно (никто кроме нас её не читает).
- В `prompts.py` — `git revert` на коммит правки.
- Уже сгенерированные pitch'и в БД не зависят от таблицы routing'а, переключение версий безопасно для исторических данных.
