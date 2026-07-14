# Дизайн: переключатели провайдера (KIE/OpenRouter) для кадров, видео, звука в Studio

**Дата:** 2026-07-14
**Ветка реализации:** `feat/openrouter-providers` (worktree от main)
**Статус:** спека готова, ждёт ревью → план → реализация

## Контекст и мотивация

KIE-TTS (elevenlabs/text-to-dialogue-v3) периодически лежит («internal error, please
try again later» даже на дефолтном примере KIE Playground) → фабрика не может озвучить
ролик. Решение Михаила: добавить **OpenRouter как альтернативного провайдера** для всех
трёх медиа-каналов, с ручным выбором в панели Studio. Не заменяем KIE — **даём выбор**:
KIE упал по звуку → ставишь галочку OpenRouter-звук; проблема с видео → OpenRouter-видео.
Каждый канал переключается независимо.

## Разведка (probe пройдены 2026-07-14, все контракты доказаны на VPS через CF-прокси)

CF-прокси = `settings.openrouter_base_url` (обходит ТСПУ, воркер ai-or-proxy).
Ключ = `settings.openrouter_api_key`, Bearer.

**КАДРЫ — Nano Banana 2 Lite** (`google/gemini-3.1-flash-lite-image`):
- `POST /chat/completions`, `modalities:["image","text"]`, prompt в messages.
- Картинка в `message.images[0].image_url.url` = `data:image/...;base64,...` → decode → png.
- Качество отличное (probe: славянская внешность — чинит дефект этничности на входе,
  фотореализм, русский текст на фартуке почти чистый). $0.25/M in + $1.50/M out токенов.

**ВИДЕО — Wan 2.6 (дефолт) / Seedance 1.5 Pro** (`alibaba/wan-2.6`, `bytedance/seedance-1-5-pro`):
- `POST {base}/videos` `{model, prompt, image_url, duration:5, aspect_ratio:"9:16"}` → 202 `{id}`.
- Поллинг `GET {base}/videos/{id}` → status pending→completed (ключи: id, generation_id,
  polling_url, status, unsigned_urls, usage).
- Скачивание `GET {base}/videos/{id}/content?index=0` **С Bearer** (без него 66б ошибка) → mp4.
- Цены/5с: Wan 2.6 $0.40, Seedance 1.5 Pro $0.26 (Seedance 2.0 отсеян — $0.76 + упал на людях).
- Модели имеют native audio/lip-sync, но озвучивают САМИ СЕБЯ (не наш текст, Seedance выдал
  английскую отсебятину) → звук модели ГЛУШИМ (muted=True, как Kling). Берём только немую картинку.

**ЗВУК — gpt-audio-mini** (`openai/gpt-audio-mini`):
- НЕ /audio/speech (там model does not exist). Через `POST /chat/completions`,
  `modalities:["text","audio"]`, `audio:{voice, format:"pcm16"}`, `stream:true`.
- Аудио base64-чанками в SSE `delta.audio.data` → собрать → base64decode → ffmpeg
  `-f s16le -ar 24000 -ac 1 -i raw.pcm out.mp3`. Русский звучит хорошо. Голоса OpenAI
  (alloy/onyx/nova/…), НЕ ElevenLabs-имена. Цена копейки.

## Что уже есть (переиспользуем)

- `subtitles_enabled` — доказанный путь протекания флага ВНУТРИ produce: воркер
  (`produce_job.py:139`, `subtitles_enabled = niche != "music_clip"`) → `director(...)` →
  `production_graph.run` → `ProductionState` → `_build_brief`/промпт → `persist_storyboard_node`
  → `save_storyboard` → `Storyboard.subtitles_enabled` (БД) → `load_approved` →
  `load_storyboard_node` → `GeneratorState` → узлы.
  ⚠️ **ВАЖНО:** субтитры вычисляются на бэке из ниши и **НЕ приходят из UI/ScriptsIn**. Наши 4
  флага — ВЫБОР пользователя в UI, поэтому их путь ДЛИННЕЕ: он начинается РАНЬШЕ (ScriptsIn +
  produce-эндпоинт), а с director и далее совпадает с путём субтитров. Не копировать «путь
  субтитров» слепо — у нас добавляется головной участок UI→ScriptsIn→воркер.
- `GET /produce-jobs/{job_id}` возвращает `final_video_path` (models.py:588).
- Медиа раздаётся по HTTP `app.mount("/media")` (открывали ролики по api.aidigitalservice.ru/media/…).
- `upload_file` заливает локальный файл → публичный URL (tempfile.redpandaai) — для image→video.
- Аудио-QA узел провайдеро-независим (работает с mp3 на диске, STT уже на OpenRouter-gemini).

---

## Секция 1 — Модель данных: три флага провайдера

Три независимые оси, каждая `"kie"` (дефолт) | `"openrouter"`:
- **`image_provider`** — старт-кадры/референсы (KIE-Nano ↔ OpenRouter Nano Banana 2 Lite).
- **`video_provider_platform`** — немое видео (KIE-Kling v2.5 ↔ OpenRouter Wan/Seedance).
- **`audio_provider`** — голос (KIE-ElevenLabs ↔ OpenRouter gpt-audio-mini).

Плюс **`video_model`** (`"wan-2.6"` дефолт | `"seedance-1-5-pro"`) — активно только при
`video_provider_platform=openrouter`, для KIE игнорируется.

⚠️ Существующее `Storyboard.video_provider` (`veo|seedance|kling` — модель ВНУТРИ KIE) НЕ
трогаем/не путаем. Новые поля — уровень платформы.

Поток (полная цепочка, точки правки):
`ScriptsIn (+4 поля, screenwriter.py:39)` → сохранить в `ContentScript` (чтобы produce-эндпоинт,
который тела не принимает, их достал) → `run_produce_job (produce_job.py:112)` прокидывает в
`director(...)` → `production_graph.run (production_graph.py:43)` → `ProductionState
(production_state.py)` → `_build_brief`/промпт → `persist_storyboard_node` → `save_storyboard
(storyboard_repo.py:19)` → **4 новые колонки в `Storyboard` (models.py:792)** (server_default
`"kie"` / `"wan-2.6"`) → `load_approved (storyboard_repo.py:78)` → `load_storyboard_node
(media_nodes.py:68)` → `GeneratorState (media_state.py:9)` расширяется 4 полями + инициализация
в `generator_graph.run_full` → узлы. **Миграция БД:** 4 колонки в ОДНОЙ ревизии,
`down_revision = "20260709_1300"` (последняя в цепочке, паттерн как
`20260709_1300_hero_voice_fields.py`), дефолты для graceful-чтения старых storyboard.

Хранение флагов (решение Михаила): **4 новые колонки в `content_scripts`** (не JSONB, не тело
produce). `POST /scripts` (screenwriter.py:66) принимает флаги в `ScriptsIn` → сохраняются в
`ContentScript` (модель models.py:815, миграция content_scripts) → `POST /scripts/{id}/produce`
(тела не меняем) → `run_produce_job` читает `row.image_provider` и т.д. из `ContentScript` →
прокидывает в `director(...)`. Итого **две миграции**: content_scripts (4 колонки) + storyboards
(4 колонки). Флаги отделены от LLM-JSONB `script`, явная схема.

⚠️ **U4 — `audio_provider` нужен РАНЬШЕ остальных флагов.** Выбор голоса решает КАСТ
(`voice_casting.assign_voices`, не узел — см. Секцию 4), а кастинг происходит до
`generate_voices_node`. Значит `audio_provider` должен быть известен на этапе кастинга (уже
в стейте после `load_storyboard_node` — проверить порядок узлов: каст должен идти ПОСЛЕ загрузки
storyboard). Смена `audio_provider` для уже кастованной ниши требует ПЕРЕСЧЁТА каста (голоса
персистятся в `content_heroes.voice_id` по нише) — тот же класс проблемы, что «битый voice_id
backfill»: старый ElevenLabs-`voice_id` в БД не переключится сам на OpenAI-голос.

## Секция 2 — Новый клиент OpenRouterMediaClient

Новый файл `backend/agents/content/factory/openrouter_media_client.py`. Base_url (CF-прокси)
`settings.openrouter_base_url` + ключ `settings.openrouter_api_key`, Bearer. Свои таймауты
(видео долгое).

**F2 — клиент ASYNC, не копия sync stt_client.** Узлы `await`-ят клиента, поэтому
`OpenRouterMediaClient` строится на `httpx.AsyncClient` и повторяет паттерн `_transport_for_test`
из `media_clients.py:28` (MockTransport-хук) — иначе юнит-тесты «на моках» (критерий 1) писать
не на чем. `stt_client` (sync `httpx.Client`) берём только как эталон чтения settings и формы
запроса, НЕ как основу.

**H2 — единый KIE-совместимый интерфейс `create_and_wait`.** KIE-узлы ждут кортеж
`(url, task_id)` от `await client.create_and_wait(model, input, max_wait, poll_interval)`.
Клиент предоставляет ТАКОЙ ЖЕ метод, диспетчеризуя по `model` (или тонкая обёртка на каждый тип
медиа), чтобы узлы почти не менялись. Внутри — три приватных пути:

- image (Nano Banana): chat, `modalities:["image","text"]`, картинка из
  `images[0].image_url.url` data:base64 → сохраняет png на диск → возвращает `(local_url, id)`.
- voice (gpt-audio): chat, `stream:true`, `modalities:["text","audio"]`, `audio.format:"pcm16"`
  → SSE-чанки `delta.audio.data` → base64decode → ffmpeg `-f s16le -ar 24000 -ac 1` pcm16→mp3.
  **H4 — проверка полноты потока:** собираем mp3 ТОЛЬКО после маркера завершения SSE (`[DONE]` /
  usage-чанк). Оборванный поток (ТСПУ/таймаут прокси на длинной реплике) → `raise`, НЕ частичный
  mp3 (у KIE ответ атомарен; частичный mp3 = тихий брак в видео). Юнит-тест: оборванный стрим →
  ошибка.
- video (Wan/Seedance): `POST {base}/videos {model, prompt, image_url, duration, aspect_ratio}`
  → 202 `{id}` → поллинг `GET {base}/videos/{id}` до `completed`.

**H1 — Bearer-скачивание видео ИНКАПСУЛИРОВАНО в клиенте.** URL `/videos/{id}/content?index=0`
требует Bearer (KIE-URL публичный). Общий `_download` (`media_nodes.py:32`) шлёт только
`User-Agent`, без Bearer, — его НЕ трогаем (регресс-риск для KIE). Вместо этого video-путь
клиента **сам скачивает mp4 с Bearer** и возвращает `(local_url_or_path, id)` уже скачанного
файла. Тогда узел не ветвится на скачивании (Секция 3 «скачивание общее» становится корректной).

## Секция 3 — Ветвление в 4 узлах

В начале узла: `client = openrouter_client if state["<flag>"]=="openrouter" else kie_client`.
Оба клиента дают один метод `create_and_wait(...) -> (url, task_id)` (Секция 2, H2), поэтому
разветвление сводится к ВЫБОРУ клиента и подстановке правильных `model`/`input`. Скачивание/
сохранение/continuity — общий код узла без изменений.

- **`ensure_ref_frames_node` + `generate_scene_frames_node`** (флаг `image_provider`):
  KIE `create_and_wait(KIE_REF_MODEL/KIE_SCENE_FRAME_MODEL)` ↔ OpenRouter-клиент тем же
  `create_and_wait` (Nano Banana внутри). Оба → png на диск, далее общий `upload_file` →
  публичный URL для image→video.
- **`generate_voices_node`** (флаг `audio_provider`): узел **не меняется** — читает `hero.voice_id`
  как сейчас (`media_nodes.py:103-107`). Развилка провайдера — в КАСТЕ и в выборе клиента, не в
  узле. Голоса — Секция 4 (F1/F3).
- **`generate_videos_node`** (флаги `video_provider_platform` + `video_model`): KIE-Kling silent
  ↔ OpenRouter (Wan/Seedance) через `create_and_wait`. Оба → немой mp4, `muted=True` (звук модели
  глушим). music_clip/Avatar-ветка (`is_music_clip`, `media_nodes.py:303,337`) ОСТАЁТСЯ на KIE
  (липсинк пения, OpenRouter не заменит) — sales_reels-сцены немые, её не задевают.
  - **H5 — флаг видео ОДИН на весь ролик** (поле storyboard, не по сценам): смешивания
    KIE/OpenRouter по сценам внутри одного ролика НЕТ. Поэтому continuity (`prev_silent_path` →
    `tail_image_url`) безопасна: при OpenRouter все немые сцены идут одним провайдером.
  - **H3 — image_url для OpenRouter-видео.** Старт-кадр льётся общим `upload_file` на внешний
    `tempfile.redpandaai`. **Probe подтвердил, что Wan/Seedance принимают именно redpandaai-URL
    в `image_url`?** Если probe кормил другим URL — это НЕПРОВЕРЕННЫЙ контракт и потенциальный
    блокер E2E. Если не подтверждено — probe image_url=redpandaai для Wan → в критерий приёмки
    ДО полного E2E (дёшево: один `POST /videos` с redpandaai-URL).

## Секция 4 — Маппинг голосов и континуити

**Голоса** (`audio_provider=openrouter`) — развилка в КАСТЕ, не в узле (F1).

Факт по коду: `generate_voices_node` (`media_nodes.py:103-107`) НЕ знает пол героя и НЕ
обращается к `VOICE_CAST`. Он читает уже готовый `hero.voice_id`, который проставляет
`voice_casting.assign_voices` заранее по ключу `f"{hero.gender}_{hero.age}"` из `VOICE_CAST`.
Значит и OpenRouter-развилку делаем ТАМ:

- Новая таблица `OPENROUTER_VOICE_CAST` (те же ключи `f"{gender}_{age}"`, значения — OpenAI-голоса
  alloy/onyx/nova/shimmer/echo/…). `assign_voices` при `audio_provider=openrouter` берёт голос
  из неё и пишет OpenAI-имя в тот же `hero.voice_id`. Узел `generate_voices_node` **не меняется**.
- **F3 — закадр (`ASSISTANT_ROLE`).** Узел берёт закадр из `cfg.ASSISTANT_VOICE_ID` (`= "Adam"`,
  ElevenLabs), отдельной строкой (`media_nodes.py:103`). Для OpenRouter нужна вторая константа
  `OPENROUTER_ASSISTANT_VOICE_ID` (напр. `"onyx"`) и ветка `if audio_provider=="openrouter"`
  именно на этой строке — единственная правка в узле голосов.
- **U1 — бренд-голос закадра МЕНЯЕТСЯ.** При `audio_provider=openrouter` закадр звучит другим
  голосом (OpenAI ≠ ElevenLabs-Adam). Это НЕ прозрачная замена: пользователь ставит галочку
  «OpenRouter-звук, потому что KIE лёг» и получает иное звучание бренда. Осознанное следствие,
  фиксируем явно — не баг.
- **Пересчёт каста при смене провайдера** (см. U4, Секция 1): `hero.voice_id` персистится по нише;
  переключение `audio_provider` требует пересоздания каста ниши, иначе в БД остаётся старый
  ElevenLabs-`voice_id` → 422 у gpt-audio. Fallback при неопределённом поле — нейтральный
  OpenAI-голос (`alloy`), как `VOICE_FALLBACK` в KIE-пути.

**Континуити** (`video_provider_platform=openrouter`): KIE-Kling принимает `tail_image_url`
(last-frame → плавный переход). Wan/Seedance — probe знаем только `image_url` (старт-кадр),
поддержку хвост-кадра НЕ проверяли. **v1: OpenRouter-видео = только старт-кадр**, tail-continuity
НЕ переносим (KIE-путь его сохраняет). Известное ограничение, НЕ блокер. Probe last_frame у Wan —
в бэклог.

## Секция 5 — Studio UI + кнопка «Скачать» + границы

**UI Studio** (тонкий, логика в API): 3 радио-селектора (KIE/OpenRouter) для кадры/видео/звук;
при video=OpenRouter — под-селектор модели (Wan 2.6 / Seedance 1.5 Pro). Панель только шлёт
значения в ScriptsIn, ничего не считает.

**Кнопка «Скачать видео»** (боль сессии — качали вручную через терминал):
- API: `GET /produce-jobs/{job_id}` добавляет готовое поле `final_video_url` рядом с
  `final_video_path` (маппинг `/app/media/…` → `https://api.aidigitalservice.ru/media/…`).
  Толстый API — UI не склеивает пути.
- UI: при `status=done` — кнопка «Скачать» (ссылка на `final_video_url`, download-атрибут) +
  опц. `<video>`-превью в панели.

**Аудио-QA**: провайдеро-независим (mp3 на диске), НЕ трогаем, работает для обоих.

**Границы (не трогаем):** freeze-tail, субтитры по репликам, multi-line, music_clip/Avatar
(на KIE), существующий `video_provider` (veo|seedance внутри KIE).

## Критерии успеха

1. `OpenRouterMediaClient` — async, единый `create_and_wait` для image/voice/video (H2),
   `_transport_for_test`-хук (F2); юнит-тесты на моках (контракты probe как эталон: image
   data:base64, voice pcm16-SSE + оборванный стрим→raise (H4), video poll+content с Bearer (H1)).
2. Миграция: 4 колонки Storyboard, дефолты kie/wan-2.6, старые storyboard читаются graceful.
3. Флаги текут ScriptsIn → БД → стейт → узлы (тест как для subtitles_enabled).
4. Ветвление узлов: image/audio/video каждый выбирает клиента по флагу; KIE-путь = регресс без
   изменений; OpenRouter-путь вызывает новый клиент.
5. Маппинг голосов В КАСТЕ (F1): при `audio_provider=openrouter` `assign_voices` пишет
   OpenAI-голос из `OPENROUTER_VOICE_CAST` (ключ `f"{gender}_{age}"`) в `hero.voice_id`; закадр →
   `OPENROUTER_ASSISTANT_VOICE_ID` (F3); узел `generate_voices_node` не меняется. Тест каста.
6. `final_video_url` в статус-эндпоинте; кнопка «Скачать» в Studio.
7. **E2E smoke** (U2 — беречь кредиты, resume недостающих сцен НЕТ, каждый упавший прогон =
   полный перегон): сначала юнит-моки (критерий 1), затем короткий ролик **на 2 сценах** и на
   **Seedance 1.5 Pro ($0.26/5с), НЕ Wan ($0.40)** — ролик целиком на OpenRouter (кадры Nano
   Banana + видео Seedance + звук gpt-audio) → просмотр глазами: картинка/этничность, немое видео
   без чужой болтовни, русский голос не обрезан (H4), субтитры, кнопка «Скачать» работает. Полный
   Wan-ролик — только после зелёного 2-сценного smoke.

## Риски

- **R1** — URL видео OpenRouter (`/content?index=0`) требует Bearer при скачивании (KIE-URL
  публичный). Инкапсулировано: video-путь клиента сам качает mp4 с Bearer (H1), общий `_download`
  не трогаем. Покрыто дизайном клиента.
- **R5 (H3)** — `image_url=redpandaai` для Wan/Seedance не подтверждён probe явно → проверить
  одним `POST /videos` ДО полного E2E. Потенциальный блокер image→video, если внешний хост режется.
- **R6 (H4)** — SSE-стрим gpt-audio может оборваться → обрезанный mp3. Клиент собирает mp3 только
  после маркера завершения потока, иначе `raise`. Аудио-QA (STT) — вторая линия защиты.
- **R7 (U1)** — бренд-голос закадра меняется при OpenRouter (OpenAI ≠ ElevenLabs). Осознанно.
- **R2** — старые storyboard без новых колонок: server_default `"kie"` → graceful, KIE-путь как
  сейчас. Не удаляем/не переименовываем `video_provider`.
- **R3** — маппинг пола для голоса: у героя должен быть определён пол (уже есть в касте). Fallback
  голос OpenRouter при неопределённом поле (нейтральный, напр. alloy).
- **R4** — continuity OpenRouter-видео без tail-frame: переходы встык, качество перехода может
  быть хуже KIE. Осознанное v1-ограничение.

## Бэклог (НЕ в этой фиче)

- Авто-fallback (KIE упал → сам переключился на OpenRouter). v1 — только ручной выбор.
- tail-frame continuity для OpenRouter-видео (probe last_frame у Wan/Seedance).
- Nano Banana для music_clip.
- VOICE_FALLBACK='River' не в каталоге ElevenLabs (отдельный техдолг KIE-звука).

## Изоляция

Worktree `.worktrees/openrouter-providers` на `feat/openrouter-providers` от main. Все
команды/коммиты оттуда. Мерж/деплой — Михаил (советник не коммитит мерж). Деплой: миграция
alembic + пересборка backend (imap делит образ). CF-прокси и OPENROUTER_API_KEY уже в .env.
