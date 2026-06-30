# UI-панель агента-контентщика (Этап 1) — дизайн

**Дата:** 2026-06-30
**Статус:** дизайн утверждён, ожидает плана реализации
**Контекст:** агент-контентщик реализован ([[project_content_agent_done_20260629]]) и работает
через CLI (`scripts/generate_content.py`). Михаилу нужен экран с кнопками вместо терминала:
выбрал тему → кнопки «Текст»/«Картинка»/«Видео» → результат на экране браузера.
Канал — витрина доверия, контент генерит платформа. Размещение — в Streamlit-админке
(Inbox), не на витрине ([[reference_domains_cloudflare]]).

---

## 1. Цель

Дать визуальную панель в Streamlit-админке для пошаговой ручной генерации Instagram-контента
через готовый агент-контентщик. Без терминала: 3 кнопки, результат (текст/картинка/видео)
на экране.

**Этап 1 (эта спека):** 3 кнопки генерации + выбор формата (9:16/16:9/1:1) + просмотр результата.
**Этап 2 (отдельная спека позже):** редактирование текста, список черновиков, отметка
«опубликовано».

**Зачем форматы:** 9:16 — Reels/сторис Instagram; 16:9 — сайт-витрина (наглядность);
1:1 — лента Instagram. KIE поддерживает все три (Nano Banana: 1:1/9:16/16:9/3:4...;
Seedance принимает aspect_ratio). Один агент покрывает все каналы.

**Не входит в Этап 1 (явно):**
- Редактирование текста в UI, история черновиков, статус «опубликовано», удаление.
- Автопостинг в Instagram (Graph API) — публикация руками.
- Фоновый раннер видео — ожидание блокирующее (крутилка).
- Изменения в графе `run()`, CLI, ядре агента.

---

## 2. Критерии успеха

1. Во вкладке «🎨 Контент»: выбор рубрики+ниши → кнопка «Создать текст» → текст на экране.
2. Кнопка «Создать картинку» → картинка на экране браузера.
3. Кнопка «Создать видео» → видео на экране браузера.
4. Можно выбрать формат (9:16/16:9/1:1) перед генерацией картинки/видео; CLI/граф без
   указания формата по-прежнему дают 9:16 (обратная совместимость).
5. Сбой KIE (картинка/видео) → понятное сообщение, черновик и текст не теряются.
5. Всё без терминала. Узлы агента/таблица/KieClient переиспользованы без изменений.
6. API-тесты зелёные (узлы/KIE замоканы).

---

## 3. Архитектура (3 слоя — «тонкий UI, толстый API»)

```
Streamlit вкладка "Контент"  (frontend/streamlit_app.py: render_content)
  │  httpx _api_post (как Hunter/Inbox)
  ▼
FastAPI роутер content.py    (НОВОЕ — backend/api/content.py)
  POST /content/draft/text          {rubric?, niche?}  → создаёт черновик + текст
  POST /content/draft/{id}/image                       → картинка к черновику
  POST /content/draft/{id}/video                       → видео к черновику
  + StaticFiles mount /media → папка media/ (раздача картинок/видео в браузер)
  │  зовёт узлы напрямую (не граф)
  ▼
generate_text_node / generate_image_node / generate_video_node  (УЖЕ ГОТОВЫ)
  │
  ▼
content_drafts (БД, УЖЕ ГОТОВА)
```

**Поток:** черновик — «корзинка», наполняется по кускам.
1. «Создать текст» → `generate_text_node` → строка в `content_drafts` (status=review, только
   текст) → возвращает `draft_id` + текст. UI кладёт `draft_id` в `st.session_state`.
2. «Создать картинку» → читает черновик по `draft_id` → `generate_image_node` → дописывает
   `image_path` → возвращает `image_url`. UI показывает `st.image`.
3. «Создать видео» → аналогично, `video_path`/`video_status` → `video_url`.

**Переиспользуется без изменений:** `content_drafts`, `KieClient`, `_load_kie_client`,
`next_pair`, `default_router`, сессия БД, промпты.
**Доработка узлов (хирургическая):** `generate_image_node`/`generate_video_node` получают
параметр `aspect_ratio: str = "9:16"` (сейчас `9:16` захардкожен на строках nodes.py:61,82).
Дефолт `9:16` — чтобы граф `run()`/CLI/cron, которые НЕ передают формат, работали как прежде
(обратная совместимость). Узел подставляет `aspect_ratio` в `input` для KIE.
**Новое:** роутер `content.py` (3 эндпоинта), `render_content()` в Streamlit, StaticFiles mount.
**Не трогаем:** граф `run()`, CLI (продолжают давать 9:16 по дефолту), таблицу, KieClient.

---

## 4. API-контракты (backend/api/content.py)

Роутер `APIRouter(prefix="/content", tags=["content"])`, паттерн как `backend/api/chat.py`
(async def, `db: Session = Depends(get_db)`, Pydantic BaseModel, HTTPException). KieClient —
через `_load_kie_client()` из graph; router LLM — `default_router` из graph.

**Сессия БД:** в API-слое использовать `get_db` (FastAPI-зависимость через `Depends`,
определена в `backend/api/leads.py`, переиспользуется роутерами hunter/sow/chat) — НЕ
`get_session` (тот для узлов/CLI как `with`). Узлы агента внутри эндпоинта получают `db`
напрямую: узлы `select_topic_node`/`persist_draft_node` принимают `session_factory`, но в
API мы НЕ зовём persist_draft_node — пишем ContentDraft напрямую через `db` эндпоинта
(текст-эндпоинт создаёт строку, image/video-эндпоинты делают UPDATE через тот же `db`).
Зовём только `generate_text_node`/`generate_image_node`/`generate_video_node` (они БД не
трогают, работают со state).

### POST /content/draft/text
```
body:  {"rubric": "niche_pain" | null, "niche": "seller" | null}
```
Если rubric/niche пусты → авто-ротация `next_pair(COUNT(*) content_drafts)`.
Логика: собрать ContentState → `await generate_text_node(state, router=default_router)` →
создать ContentDraft (id=uuid4, status="review", post_text, rubric, niche, video_status="skipped",
image_path=None, video_path=None) → commit.
```
200: {"draft_id": "<uuid>", "rubric": "...", "niche": "...",
      "post_text": "...", "image_path": null, "video_path": null,
      "video_status": "skipped"}
503: {"detail": "LLM недоступен, попробуйте позже"}   # LLMChainExhaustedError
```

### POST /content/draft/{draft_id}/image
```
body: {"aspect_ratio": "9:16" | "16:9" | "1:1"}   # дефолт "9:16" если не задан
```
Валидация: `aspect_ratio` ∈ {"9:16","16:9","1:1"} (иначе HTTP 422). Логика: прочитать
ContentDraft по draft_id (404 если нет) → собрать ContentState из строки →
`await generate_image_node(state, client=_load_kie_client(), aspect_ratio=aspect_ratio)` →
если узел вернул image_path → UPDATE строки → вернуть. Деградация узла (image_path=None)
пробрасывается как ok=false.
```
200 happy:     {"draft_id": "...", "image_path": "media/content_drafts/<...>.png",
                "image_url": "/media/content_drafts/<...>.png", "ok": true}
200 degraded:  {"draft_id": "...", "image_path": null, "image_url": null,
                "ok": false, "error": "<кратко>"}
404:           {"detail": "Черновик не найден"}
```

### POST /content/draft/{draft_id}/video
```
body: {"aspect_ratio": "9:16" | "16:9" | "1:1"}   # дефолт "9:16"
```
Аналогично image: валидация формата → `generate_video_node(state, client=..., aspect_ratio=aspect_ratio)`,
дописывает `video_path`/`video_status`.
```
200 happy:     {"draft_id": "...", "video_path": "...", "video_url": "/media/...",
                "video_status": "ok", "ok": true}
200 degraded:  {"draft_id": "...", "video_path": null, "video_url": null,
                "video_status": "failed", "ok": false, "error": "<кратко>"}
404:           {"detail": "Черновик не найден"}
```

### Контрактные решения
1. **БД хранит путь (`image_path`), браузер получает URL (`image_url`).** Для этого
   FastAPI раздаёт папку `media/` как статику: `app.mount("/media", StaticFiles(directory=MEDIA_ROOT))`
   в main.py (2 строки). `image_url` = `/media/...` = относительный путь от `image_path`.
   Работает, даже если Streamlit и backend на разных хостах.
2. **Эндпоинты async.** Узлы async → `async def` эндпоинт, `await generate_*_node(...)`.
   ContentState собирается из строки content_drafts (читаем что есть, дополняем).
3. **Деградация → HTTP 200, не 500.** Сбой KIE на картинке/видео — штатная деградация
   (как в агенте): ok=false, текст и черновик сохранены. 500 только на неожиданных ошибках.
4. **Видео — долгий вызов (до 180с).** Эндпоинт не ставит свой таймаут короче VIDEO_MAX_WAIT;
   Streamlit-клиент для /video поднимает httpx-таймаут до ~200с.

---

## 5. Streamlit-вкладка (frontend/streamlit_app.py: render_content)

6-я вкладка в `st.tabs` (строка ~1329), рядом с Inbox/Review/Weights/Hunter/Inbound.
Функция `render_content()` по паттерну существующих рендеров, через хелперы `_api_post`.

**Раскладка:**
```
🎨 Контент
Рубрика: [selectbox 5 рубрик]   Ниша: [selectbox 6 ниш]
[ ✍️ Создать текст ]
─── (после текста) ───
Черновик #<id8> · <rubric> · <niche>
[ текст поста в рамке ]
Формат: ( ) 9:16 Reels/сторис  ( ) 16:9 сайт  ( ) 1:1 лента     ← st.radio, дефолт 9:16
[ 🖼 Создать картинку ]  [ 🎬 Создать видео ]    ← оба используют выбранный формат
[ st.image(image_url) ]  [ st.video(video_url) ]
[ 🔄 Новый черновик ]
```

Формат (`st.radio`, значения 9:16/16:9/1:1, дефолт 9:16) хранится в `st.session_state`,
передаётся в body запросов image/video. Можно сменить формат и перегенерить — получишь
тот же контент в другом соотношении (вертикаль для Reels, горизонталь для сайта).

**Состояние (`st.session_state`):**
- `content_draft_id` — None пока не создан текст; тогда видны только селекторы + «Создать текст».
- После «Создать текст» → сохранить draft_id, показать текст, разблокировать картинку/видео.
- Картинку/видео можно жать повторно (перегенерация).
- «Новый черновик» → сбрасывает content_draft_id и связанные поля.

**Крутилки (блокирующее ожидание — выбор Михаила):**
- `st.spinner("Генерирую текст...")`
- `st.spinner("Генерирую картинку...")`
- `st.spinner("Генерирую видео, до 3 минут...")`

**Деградация:** API вернул `ok=false` → `st.warning("<тип> не удалось создать: <error>. Попробуйте ещё раз.")`. Текст и кнопки остаются.

**Рубрики/ниши** в selectbox берутся из тех же списков, что в агенте (RUBRICS/NICHES из
`backend.agents.content.config`) — единый источник, не дублировать. Показывать
человекочитаемые подписи (опционально из словаря в UI), значение — машинный ключ.

---

## 6. Тестирование

Концентрируемся на API (тонкий UI не тестируем — ручная приёмка).

**API-тесты** (`tests/test_content_api.py`, FastAPI TestClient, узлы/KIE замоканы):
- POST /content/draft/text → создаёт строку content_drafts, возвращает draft_id + текст
- text с авто-ротацией (пустые rubric/niche) → берёт next_pair
- LLM упал (LLMChainExhaustedError) → HTTP 503
- POST /{id}/image happy → image_path записан в БД, image_url в ответе, ok=true
- POST /{id}/image с aspect_ratio="16:9" → узел вызван с этим форматом (проверка проброса)
- POST /{id}/image с невалидным aspect_ratio (напр. "4:5") → HTTP 422
- POST /{id}/image при сбое KIE → HTTP 200, ok=false, image_path остался null
- POST /{id}/video happy → video_path, video_status="ok"
- POST /{unknown_id}/image → HTTP 404

**Тест узлов** (`tests/test_content_nodes.py` — добавить): `generate_image_node`/
`generate_video_node` без `aspect_ratio` → дефолт 9:16 в input (обратная совместимость);
с `aspect_ratio="16:9"` → этот формат в input для KIE.
- StaticFiles mount: /media/<file> отдаёт файл (или проверка регистрации mount)

Тесты синхронные (паттерн проекта: FastAPI TestClient синхронный; async-узлы внутри
эндпоинта гоняются самим FastAPI). НЕ @pytest.mark.asyncio.

**Не тестируем (YAGNI):** Streamlit-рендер (ручная приёмка), реальные вызовы KIE (моки),
Этап-2 функции.

**Ручная приёмка Этапа 1 (критерий успеха):** открыть вкладку → выбрать нишу → 3 кнопки →
увидеть текст, картинку, видео на экране браузера, без терминала.

---

## 7. Открытые вопросы / на потом (Этап 2 и инфра)

- **Общий доступ к папке `media/`.** На проде Streamlit и backend в Docker — папка `media/`
  должна быть общим volume (или StaticFiles на backend, а Streamlit ходит по URL). Проверить
  при деплое; для локального запуска (одна машина) проблемы нет.
- **Дедуп параллельных запусков** (защита кредитов KIE) — общий backlog агента
  ([[project_content_agent_done_20260629]] §8). UI упрощает случайный двойной клик —
  на Этап 2 рассмотреть блокировку кнопки во время генерации.
- **Этап 2:** редактирование текста, список черновиков, «опубликовано», удаление.
- **Авторизация.** Вкладка внутри Streamlit-админки (basic-auth уже есть на app.aidigitalservice.ru,
  [[project_sprint75_done_20260519]]) — отдельной авторизации эндпоинтов в Этапе 1 не делаем,
  но `/content/*` доступны на api.aidigitalservice.ru без auth — отметить риск, решить в Этапе 2
  (или ограничить mount/эндпоинты).
