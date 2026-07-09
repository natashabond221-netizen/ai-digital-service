# Замена видео немых сцен: Veo3 Fast → Kling v2.5 Turbo (image→video)

**Дата:** 2026-07-09
**Ветка:** `feat/kling-silent-scenes` (worktree, от `origin/main`)
**Автор:** агент контент-фабрики (советник; merge — Михаил через GitHub PR)

## Проблема

Первый полный e2e-прогон линии (2026-07-09) вскрыл два дефекта, оба завязаны на
видео-генерацию **немых (b-roll) сцен** через Veo3 Fast:

- **ДЕФЕКТ 0 (блокер):** veo падает по таймауту 300с/сцену → produce зависает, mp4
  не собирается. Veo работает text→video, часть сцен не укладывается в таймаут.
- **ДЕФЕКТ 1 (этничность):** veo генерит людей **с нуля**, игнорируя наши
  Nano-Banana кадры → «чужие лица» вместо нашего каста.

Говорящие сцены уже на **Kling Avatar** (image+audio→video, липсинк) — корректны,
**не трогаем**.

## Цель

Перевести немую (b-roll) ветку `generate_videos_node` с `generate_video_veo` на
**Kling v2.5 Turbo image→video** (`kling/v2-5-turbo-image-to-video-pro`). Kling
анимирует **наш** старт-кадр → физически не может подставить чужого человека
(чинит ДЕФЕКТ 1), а image→video стабильнее text→video (меньше брака → меньше
VLM-QA-retry).

**Важная оговорка (доказано smoke-ом):** переход НЕ решает ДЕФЕКТ 0 *по скорости* —
генерация Kling ≈ **302с**, не быстрее veo. Фикс зависания produce — это **фоновый
produce** (отдельный агент, ветка `feat/background-produce`). Здесь мы лишь
поднимаем `VIDEO_MAX_WAIT`, чтобы Kling **не падал** по таймауту, и повышаем
надёжность самой генерации (image→video). Полное устранение зависания — вне этой
ветки.

## Выверенный контракт Kling (smoke 2026-07-09, живьём, 42 кр)

Проверено одним `createTask` с обоими кадрами; результат — валидный mp4
(h264/aac, 1076×1924, 5.09с).

- **model:** `kling/v2-5-turbo-image-to-video-pro`
- **Эндпоинты:** POST `/api/v1/jobs/createTask`, GET `/api/v1/jobs/recordInfo?taskId=`
  — **те же, что уже реализует `KieClient`** (`backend/services/kie_client.py`).
- **input:** `prompt` (обяз, ≤2500), `image_url` (обяз, публичный URL, jpg/png ≤10MB),
  `tail_image_url` (опц — хвостовой кадр для continuity), `duration` `"5"`|`"10"`,
  `negative_prompt`, `cfg_scale` 0–1.
- **Ответ createTask:** `data.taskId`.
- **Поллинг recordInfo:** `data.state` — **`"generating"`** (в процессе; в доке было
  `"waiting"` — ОПРОВЕРГНУТО живьём), `"success"`, `"fail"`. При success —
  `data.resultJson` (**JSON-СТРОКА**) → распарсить → `resultUrls[0]`. При fail —
  `data.failCode`/`data.failMsg`.
- **Auth:** Bearer `KIE_API_KEY` (тот же ключ).
- **Цена:** 42 кредита / 5с. **Время:** ~302с.

`KieClient._poll` уже трактует всё, кроме `success`/`fail`, как «ждём дальше», а
`_extract_url` уже парсит `resultJson` как JSON-строку → **отдельный клиент как у
veo НЕ нужен**, немая ветка ложится на `client.create_and_wait(...)`.

## Архитектура решения

### Компонент 1 — старт-кадр немой сцены (новое)

Kling требует **обязательный** `image_url`. У немых сцен сейчас `scene_frame=None`
(`generate_scene_frames_node` строит кадр только для сцен с `dialogue`,
media_nodes.py:177). Решение (утверждено): генерить лёгкий старт-кадр немой сцены
через **`google/nano-banana`** (text→image, тот же контракт, что ref_frames:
`input={"prompt","aspect_ratio":"9:16","output_format":"png"}`, ~4 кр) **внутри
немой ветки** `generate_videos_node`, по `provider_prompt` сцены.

Компромисс (принят Михаилом): небольшое смешение ответственности (генерация кадра
в видео-узле), зато немая ветка самодостаточна и `generate_scene_frames_node` —
и, значит, говорящие сцены — **не трогается**. Изолируется в helper-функции
`_silent_start_frame(...)` для тестируемости.

### Компонент 2 — continuity через `tail_image_url` (замена костыля)

Текущий костыль: last-frame предыдущей немой сцены (`prev_silent_path` →
`extract_last_frame` → upload) передавался как **стартовый** кадр veo. Заменяем:

- `image_url` немой сцены = свой Nano-старт-кадр (Компонент 1).
- `tail_image_url` = last-frame предыдущей немой сцены, **если** `is_continuity` и
  есть `prev_silent_path` (тот же `extract_last_frame` + upload, что сейчас).
- Первая немая сцена (нет prev) → без `tail_image_url`, только `image_url`. Это
  корректно: `tail_image_url` опционален.

`prev_silent_path` остаётся как источник last-frame (логика «continuity только от
предыдущей НЕМОЙ сцены» сохраняется — иначе лицо из avatar-сцены как хвост заезда
машины = мусор).

### Компонент 3 — вызов Kling через KieClient (замена generate_video_veo)

В немой ветке `generate_videos_node` (media_nodes.py:309–336) заменить:

```
url = await generate_video_veo(prompt, aspect_ratio="9:16", image_url=start_image, ...)
task_id = None
```
на:
```
url, task_id = await client.create_and_wait(
    model=cfg.KIE_SILENT_VIDEO_MODEL,
    input={"prompt": prompt, "image_url": start_frame_url,
           "duration": "5", "negative_prompt": cfg.KLING_NEGATIVE_PROMPT,
           "cfg_scale": cfg.KLING_CFG_SCALE,
           **({"tail_image_url": tail_url} if tail_url else {})},
    max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
muted = True
```

Kling теперь отдаёт реальный `task_id` (в отличие от veo, где было `None`) → аудит
улучшается. QA-retry-джиттер промпта (attempts≥1) сохраняется как есть.

### Компонент 4 — конфиг

`media_config.py`:
- `KIE_SILENT_VIDEO_MODEL = "kling/v2-5-turbo-image-to-video-pro"` (новая константа).
- `KLING_NEGATIVE_PROMPT`, `KLING_CFG_SCALE = 0.5` (значения из smoke).
- `VIDEO_MAX_WAIT` → **600с**, читается из env `VIDEO_MAX_WAIT_S` (дефолт 600),
  единый стиль с job-агентом (тот вынес ref/frame/video-таймауты в .env, 78f2cbb).
- `DEFAULT_VIDEO_PROVIDER = "veo"` → `"kling"` (метка провайдера для prompt_library;
  на развилку генерации НЕ влияет — она в коде узла).
- `.env.example`: добавить `VIDEO_MAX_WAIT_S=600`.

### Что НЕ трогаем

- `generate_scene_frames_node`, говорящая ветка (Kling Avatar), TTS/ref-узлы.
- `generate_video_veo` в media_clients.py — **оставляем** (мёртвый код по правилу
  CLAUDE.md §3 «не удалять чужой неиспользуемый код без запроса»; упомянуть в PR).
- `assembly_nodes` — глушение немых сцен на уровне клипа сохраняется: Kling-mp4
  несёт родную aac-дорожку (как veo), muted-контракт `scene_videos` не меняется.
- Зона `screenwriter.py`/backend job-слой — параллельный агент `feat/background-produce`.

## Данные и поток

`generate_videos_node` (немая ветка), на каждую немую сцену:

1. Собрать `provider_prompt` (как сейчас) + QA-джиттер при повторе.
2. `_silent_start_frame(client, prompt, niche, index)` → Nano text→image → локальный
   png → `upload_file` → `start_frame_url` (обяз. `image_url`).
3. Если `is_continuity` и `prev_silent_path`: `extract_last_frame` → upload →
   `tail_url` (опц. `tail_image_url`).
4. `client.create_and_wait(model=KIE_SILENT_VIDEO_MODEL, input=…)` → url, task_id.
5. `_download` mp4 → `scene_videos` запись (`muted=True`, `task_id` реальный).
6. `prev_silent_path = str(dest)` (источник continuity для следующей немой).

Graceful посценно сохраняется (сбой сцены → path=None, errors+), как сейчас.

## Обработка ошибок

- Сбой Nano старт-кадра / Kling / upload / download → тот же `except`, что сейчас:
  `logger.warning` + `errors.append` + запись `path=None, status="failed"`. Линия
  не падает, остальные сцены генерятся.
- `KieClient` бросает `KieTimeoutError`/`KieError` — ловится общим `except`.

## Тестирование (TDD)

Существующие тесты немой ветки (`generate_video_veo` мокался) переписываются на
Kling через `client` (KieClient мокается, как у говорящей ветки). Новые/правленые:

1. **Немая сцена без continuity** → `create_and_wait` вызван с `model=Kling`,
   `image_url`=старт-кадр, **без** `tail_image_url`. task_id проброшен в scene_videos.
2. **Немая сцена с continuity** (is_continuity + prev_silent_path) → в input есть
   `tail_image_url` = uploaded last-frame предыдущей.
3. **Старт-кадр генерится через Nano** (`_silent_start_frame`): мок Nano-вызова,
   проверка что его url ушёл как `image_url`.
4. **Первая немая сцена** (нет prev) → без tail, не падает.
5. **Graceful:** сбой Kling → scene_videos path=None, errors+, линия продолжает.
6. **muted=True** у Kling-немой (глушение в assembly не ломается).
7. **VIDEO_MAX_WAIT из env** `VIDEO_MAX_WAIT_S` (дефолт 600).
8. Говорящая ветка (Kling Avatar) — регресс-тест: не затронута.

Прогон: `.venv/bin/python -m pytest` из главного дерева с `PYTHONPATH` на worktree
(venv gitignored, живёт в главном дереве).

## Критерии успеха

- [ ] Немая ветка вызывает Kling через KieClient (не veo), контракт совпадает со smoke.
- [ ] Старт-кадр немой сцены генерится (Nano) и уходит как обяз. `image_url`.
- [ ] Continuity через `tail_image_url` (не через start-кадр veo-костыль).
- [ ] `VIDEO_MAX_WAIT`=600 из env, Kling (302с) не падает по таймауту.
- [ ] Все тесты зелёные; говорящая ветка не задета.
- [ ] `DEFAULT_VIDEO_PROVIDER="kling"`.

## Вне scope

- Фоновый produce (полный фикс зависания ДЕФЕКТА 0) — агент `feat/background-produce`.
- ДЕФЕКТЫ 2/3 (пол голоса, каст голосов) — отдельный блок «качество фабрики».
- Удаление мёртвого `generate_video_veo` — по отдельному запросу Михаила.
