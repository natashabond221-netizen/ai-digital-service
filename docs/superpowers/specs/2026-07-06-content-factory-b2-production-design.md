# Content Factory B2 — Производственная линия (медиа + монтаж) — дизайн

**Дата:** 2026-07-06
**Статус:** дизайн согласован, готов к планам реализации
**Автор:** архитектура AI Digital Service
**Спека системы:** [2026-07-02-content-factory-design.md](2026-07-02-content-factory-design.md)
**Предыдущий этап:** [2026-07-02-content-factory-b1-brain.md (план B1)](../plans/2026-07-02-content-factory-b1-brain.md)

## Контекст

B1 («мозг линии») готов и зелёный на ветке `feat/content-factory-clean`: узлы
`load_topic → ensure_cast → direct_storyboard → engineer_prompts` выдают
**валидированный `VideoBrief` + `scene_prompts`** (список dict `{index,
provider_prompt, is_continuity, cast}`) — без единого вызова медиа-API. B2
достраивает линию до готового ролика в `content_drafts` (status=review).

Спека всей системы (2026-07-02) описывала Граф B концептуально с узлами
generate_assets/assemble/persist_draft. Этот документ уточняет B2 по итогам
брейншторма 2026-07-06 и **корректирует три расхождения** с исходной спекой,
выявленные из реального кода и ручной R&D-сессии (`media/reels_demo/`):

1. **Медиа — из разнородных источников**, не «Grok всё в одном». Опорой берётся
   доказанный ручной пайплайн `media/reels_demo/` + `assemble_reel.sh`: говорящие
   сцены = TTS-голос → Nano Banana **Pro** (герой в обстановке) → **Kling Avatar**
   (image+audio); немые сюжетные = Veo/Seedance text-to-video без звука; фон-музыка
   и SFX отдельно. Не гипотеза «один вызов Grok».
2. **Фон-музыка генерируется** (Suno через KIE), а не берётся статикой из библиотеки.
3. **Human-in-the-loop гейт — ПЕРЕД дорогой генерацией** (бриф → апрув → медиа),
   а не после.

## Цели

- Достроить производственную линию: approved-раскадровка → готовый вертикальный
  Reels (720×1280) в `content_drafts` на финальный аппрув.
- Защитить кредиты KIE: дорогая медиа-генерация запускается только после
  человеческого аппрува валидированной раскадровки.
- Обобщить выстраданный монтажный рецепт `assemble_reel.sh` под **переменное**
  число сцен (4–6) из брифа.
- Наполнять `prompt_library` успешными промптами (топливо для few-shot B1).

## Модель работы: гейт перед генерацией, разные запуски

```
─── B1 (готов) ──────────────────────────────────────────────
load_topic → ensure_cast → direct_storyboard → engineer_prompts
                                                      │
                                              persist_storyboard   ← НОВОЕ (довесок к B1)
                                                      │
                                              ┌───────┴────────┐
                                              │  storyboards   │  status: draft
                                              │ (новая таблица)│
                                              └───────┬────────┘
                            ⛔ HUMAN GATE (вне графа): человек апрувит draft→approved
                                                      │
─── B2 (один рантайм-граф, читает approved) ─────────────────
B2a Генератор:
  load_storyboard → generate_voices → ensure_ref_frames
                  → generate_scene_frames → generate_videos → generate_music
B2b Монтаж:
                  → assemble → persist_prompts → persist_draft → END
                                                      │
                          content_drafts (status=review) + storyboards(status=produced)
```

- **B2a и B2b — один связный граф** `production_b2_graph` (одна производственная
  линия от approved-раскадровки до черновика). На **два плана реализации** режем
  только для промежуточного мержа/тестирования — рантайм-гейта между ними нет.
- **Human gate** — вне графа, между запусками B1 и B2: человек меняет
  `draft→approved` (UI/CLI — отдельный этап, не входит в B2a/B2b).
- B1 и B2 — **разные запуски LangGraph** (совпадает с моделью «планирование ↔
  производство развязаны» из системной спеки).

## Таблица `storyboards` — мост B1 → человек → B2

Единственная новая таблица. Новая ревизия Alembic от последней (`20260702_1200`
уже зафиксирована B1 в этой ветке — правка задним числом сломала бы прогнанные
миграции).

```
storyboards
├ id: UUID PK                   # gen_random_uuid()
├ created_at: timestamptz       # now()
├ niche: str(64)
├ topic: text
├ plan_id: UUID | null          # ссылка на content_plan (откуда тема)
├ video_provider: str(64)       # провайдер НЕМЫХ text-to-video сцен (veo | seedance).
│                               # Говорящие сцены всегда идут через Kling Avatar —
│                               # это поле их НЕ касается (иначе ловушка на реализации).
├ subtitles_enabled: bool
├ brief: JSONB                  # VideoBrief целиком (model_dump)
├ scene_prompts: JSONB          # список dict из engineer_all
├ status: str(16)               # draft → approved → in_production → produced | failed
└ draft_id: UUID | null         # ссылка на content_drafts после B2b
```

**JSONB для brief/scene_prompts:** `VideoBrief` — вложенная Pydantic-структура
(hero, cast[], scenes[]); разворачивать в реляционные таблицы сцен —
оверинжиниринг для «фабрики для себя» (читает её только Python, не SQL по полям
сцен). `VideoBrief.model_validate(row.brief)` на входе B2a восстанавливает
типизированный объект. Паттерн `content_drafts.kie_task_ids` (JSONB).

**`video_provider`/`subtitles_enabled` продублированы в колонки** (хотя есть и
внутри `brief`), чтобы B2a читал/фильтровал их без разворачивания JSONB.

**Кто что делает:**
- `persist_storyboard` (B1): `INSERT status='draft'`, `brief=brief.model_dump()`,
  `scene_prompts=[...]`.
- Человек (вне графа): `draft → approved`.
- `load_storyboard` (B2a): читает первую `approved` ниши (или по явному
  `storyboard_id`), `approved → in_production`, `model_validate`.
- `persist_draft` (B2b): создаёт `content_drafts`, проставляет
  `storyboards.draft_id` и `status='produced'`.

**Статусы `in_production`/`failed`** — обсервабельность + защита от двойного
прогона (паттерн `content_plan`).

## Довесок к B1: узел `persist_storyboard`

Пятый узел графа B1 (`production_graph.py`), после `engineer_prompts`:
пишет `VideoBrief` + `scene_prompts` в `storyboards` (status=draft), возвращает
`storyboard_id`. Закрывает разрыв «где живёт бриф между запусками». Sync-узел БД,
паттерн `persist_plan_node`.

## B2a Генератор — узлы по типу ассета (Подход Б)

Разделение по типу ассета: каждый узел = один провайдер + одна ответственность +
своя graceful-деградация (принцип CLAUDE.md «декомпозируй на под-агентов»,
паттерн раздельных `generate_image_node`/`generate_video_node` контентщика).

**Два класса сцен (доказано ручной R&D — определяет топологию):** сцена с
`dialogue` и без неё идут **разными путями** генерации. Смешивать нельзя: немую
сцену через Avatar нечего липсинкать, говорящую через text-to-video → плывёт
лицо + чужой звук.

| Класс | Путь генерации |
|-------|----------------|
| **Говорящая** (`dialogue` есть) | голос (TTS) → фото-в-обстановке (Nano Banana **Pro**) → **Kling Avatar** (image_url=scene-frame + audio_url=voice) |
| **Немая сюжетная** (`dialogue` пусто) | text-to-video (Veo/Seedance по `provider_prompt`), звук выкинуть (`-an`/`anullsrc`) на уровне клипа |

Отсюда **порядок обязан быть** `generate_voices → …_scene_frames →
generate_videos`: для Kling Avatar голос — **вход** видео, а не выход. Это
переворачивает наивный порядок «видео → голос».

**Довесок к `ProductionState`:**
```
storyboard_id: str | None
scene_voices: list[dict]        # [{index, path|None}] — только сцены с dialogue
ref_frames: dict[str, str]      # role → путь к «паспортному» кадру каста
scene_frames: list[dict]        # [{index, path|None}] — герой В ОБСТАНОВКЕ (говорящие сцены)
scene_videos: list[dict]        # [{index, path|None, task_id, status, muted: bool}]
music_path: str | None
final_video_path: str | None
draft_id: str | None
```

**1. `load_storyboard_node`** (sync, БД) — читает approved-раскадровку (по
`storyboard_id` или первую approved ниши), `model_validate → brief`,
восстанавливает `scene_prompts`, `video_provider`, `subtitles_enabled`; переводит
`approved→in_production`. **Фатал** если approved нет (нечего производить).

**2. `generate_voices_node`** (async, TTS) — **первым из медиа**, т.к. голос —
вход Kling Avatar. По сценам с `dialogue`: voice-дорожка (TTS-провайдер/голос —
параметр настроек, дефолт ElevenLabs, ср. `media/tts_test/eleven_v3.mp3`).
**Graceful**: нет голоса → говорящая сцена деградирует к text-to-video-пути.

**3. `ensure_ref_frames_node`** (async, KIE nano-banana) — по каждому персонажу
`cast` генерит «паспортное фото» (first-frame reference) из `appearance`, если у
героя ещё нет `ref_image_path`; сохраняет в `content_heroes.ref_image_path` для
переиспользования. **Graceful**: нет паспорта → scene-frame генерится по толстому
промпту без reference.

**4. `generate_scene_frames_node`** (async, KIE **Nano Banana Pro**) — **ключевое
звено «дорогого» ролика** (полдня R&D). Только для говорящих сцен: паспорт героя
(из узла 3) + промпт обстановки сцены (`visual_desc` + реквизит) → фото **героя В
СЦЕНЕ** (в машине/кафе/у СТО, с телефоном/ключами). Без этого — голая говорящая
голова на студийном фоне, «суховато, не кино». **Graceful**: нет scene-frame →
сцена деградирует к text-to-video.

**5. `generate_videos_node`** (async, KIE + ffmpeg) — **развилка по классу сцены**:
- **Говорящая:** `kling/ai-avatar-standard`, вход `image_url=scene_frame[i]` +
  `audio_url=scene_voice[i]`. Длина клипа = длине аудио (Kling обрезает под
  озвучку — assembler это учитывает через ffprobe, см. Монтаж).
- **Немая:** text-to-video (`provider_prompt`), `muted=True` (звук глушится на
  уровне клипа). Где `is_continuity=True` — **извлекает последний кадр предыдущего
  mp4 через ffmpeg** → стартовый image-input (ViMax continuity).

**Graceful** посценно: упавшая сцена → `path=None, status='failed'`, монтаж
соберёт из уцелевших. **Ретраи**: `KieClient` уже ретраит 5xx на HTTP-уровне;
транзиентные Internal Error 500 (Veo/Seedance) не должны ронять сцену на первом
сбое — если HTTP-ретраев мало, добавить пере-создание задачи ×2 перед `failed`.

**6. `generate_music_node`** (async, KIE→Suno) — фоновая музыка под
настроение/хронометраж через `KieClient.create_and_wait(model=KIE_MUSIC_MODEL,
...)`. Промпт музыки — из `style_preset` + `niche` (адаптивно). **Graceful**: нет
музыки → ролик без фона.

**Модели/провайдеры — в конфиг, не хардкод** (CLAUDE.md): `KIE_REF_MODEL`
(паспорт), `KIE_SCENE_FRAME_MODEL` (Nano Pro), `KIE_AVATAR_MODEL` (Kling),
`KIE_MUSIC_MODEL` (Suno), TTS-провайдер/голос; text-to-video-модель немых сцен —
из `storyboard.video_provider`.

> **Проверяемое предположение (Suno):** `kie.ai/market` отдаёт 403 из
> автоматики — точный идентификатор Suno не подтверждён на этапе дизайна.
> `KIE_MUSIC_MODEL` кладём в конфиг с пометкой «уточнить идентификатор на
> kie.ai/market перед прогоном». Если Suno в KIE нет — меняется только
> конфиг/отдельный клиент, узел `generate_music_node` не трогаем (клиент
> «тупой»: model — параметр).

**Порядок B2a:** `load_storyboard → generate_voices → ensure_ref_frames →
generate_scene_frames → generate_videos → generate_music`. Все после
`load_storyboard` — graceful; `load_storyboard` — фатал.

## B2b Монтаж — обобщение `assemble_reel.sh` под N сцен

`media/reels_demo/assemble_reel.sh` — доказанный рецепт, захардкоженный под 6
сцен. Монтажёр обобщает: N сцен из брифа, offset'ы вычисляются из фактических
длительностей (`ffprobe`), а не константами.

**Модуль `assembler.py`** — сборка `filter_complex` по N сценам (детерминированная
строка команды). Приёмы, переносимые 1:1 из скрипта:

- **Нормализация + pad:** каждая сцена → `scale=720:1280 + pad + fps=30 +
  yuv420p`, в конец `tpad`(стоп-кадр)+`apad`(тишина) `PAD=0.6с` — реплики на
  acrossfade не наползают.
- **Склейка:** видео `xfade` + аудио `acrossfade`, `XF=0.5`; offset'ы
  **вычисляются** циклом из `ffprobe`-длительностей (`O_k = Σd − k·XF`). fade-in/out
  на краях.
- **Голос — ТОЛЬКО `acrossfade` + pad, НИКОГДА `adelay+amix` голосов** (урок
  R&D: adelay+amix обрывает звук после первой сцены). Для avatar-сцен длина клипа
  уже = длине озвучки, голос вшит в клип; acrossfade сшивает дорожки без обрыва.
- **Немые сцены глушить НА УРОВНЕ КЛИПА** (`anullsrc`/`-an` до склейки), НЕ на
  финальной дорожке — иначе чужая музыка Veo/Seedance лезет поверх Suno (был
  последний баг перед утверждением ролика).
- **Длина avatar-клипа — из `ffprobe`, не из `scene.duration_sec`:** Kling Avatar
  режет видео под озвучку, брифовый `duration_sec` для говорящих сцен — оценка.
  offset'ы и так считаются из фактических `ffprobe`-длительностей, поэтому
  фактическая длина учитывается автоматически.
- **Фон-музыка (Suno):** `sidechaincompress` (ducking — музыка приглушается под
  речь), **отдельным проходом** (урок скрипта: надёжнее).
- **SFX:** сцены с `scene.sfx` → notify-звук с `adelay` на **вычисленный** offset
  начала сцены. Источник SFX = **ffmpeg-синтез** (дефолтный notify-тон
  `sine 1568+2093Hz`) или библиотека, **НЕ `elevenlabs/sound-effect-v2`**
  (стабильный 500). Тон — дефолт notify, не универсальный (см. бэклог: SFX-профиль
  в конфиг ниши).
- **Кодирование финала:** `main profile + bt709` (color_primaries/trc/colorspace).
  Без явного bt709 QuickTime получает `color_space=unknown` и рисует чёрное — весь
  ролик выглядит битым.
- **Субтитры (тумблер):** `subtitles_enabled=True` → ASS из `subtitle_ru` по
  таймингам сцен, прожиг; иначе шаг пропускается.

**Узлы B2b:**

**1. `assemble_node`** (sync, ffmpeg через subprocess) — собирает финальный mp4
из `scene_videos` (уцелевших), `scene_voices`, `music_path`. Провал ffmpeg —
**фатал** (без ролика нет черновика), но с деградацией: часть сцен `path=None` →
собираем из оставшихся, пишем в errors.

**2. `qa_brightness_node`** (sync, ffmpeg signalstats) — дешёвый программный
QA-гейт после сборки: меряет `YAVG` кадров через `signalstats`. Если яркость ~0
**по всей длине** → реальный брак (пишет в errors, помечает черновик); если ~0
**только на краях** — это fade-in/out, норма. Ловит «чёрный ролик» программно,
не доверяя плееру. **Graceful**: сбой QA не роняет пайплайн.

**3. `persist_prompts_node`** (sync, БД) — `provider_prompt` каждой **снятой**
сцены → в `prompt_library` (provider, scene_type, prompt_template, rating=0,
example_result=путь). Наполняет few-shot для будущих прогонов B1. **Graceful**.
Обновление рейтингов по метрикам — **отдельный этап** (фидбэк собирается вручную
позже; в B2 не входит).

**4. `persist_draft_node`** (sync, БД) — создаёт `content_drafts`
(video_path=final, status=review, errors, kie_task_ids), проставляет
`storyboards.draft_id` и `status='produced'`. Переиспользует существующую
`ContentDraft`.

**Порядок B2b:** `assemble → qa_brightness → persist_prompts → persist_draft → END`.

## Обработка ошибок

- **Graceful по слоям** (паттерн контентщика): медиа-узлы (ref-кадр, видео сцены,
  голос, музыка) — сбой → path=None + errors+, идём дальше. `load_storyboard`
  (нет approved) и `assemble` (нет ролика) — фатально.
- try-except вокруг всех сетевых (KIE, TTS, LLM) и subprocess (ffmpeg) —
  принцип CLAUDE.md.
- Факт деградации пишется в `state["errors"]` и далее в `content_drafts.errors`
  (обсервабельность).
- Логирование каждого узла (`loguru`): Input → Reasoning → Tool Call → Output.

## Тестирование

- Unit на каждый узел (моки `KieClient`/router/session — паттерн B1):
  ref-кадр не перегенерится если есть; упавшая сцена не роняет `generate_videos`;
  голос только для сцен с dialogue; **говорящая сцена идёт по Avatar-пути,
  немая — по text-to-video** (развилка по dialogue); scene-frame только для
  говорящих; continuity прокидывает last-frame; музыка graceful.
- **`assembler.py` — юнит-тест на ПОСТРОЕНИЕ ffmpeg-команды** (детерминированная
  строка), НЕ запуск бинарника: корректность offset'ов, числа входов,
  ducking-цепочки, ASS-прожига для 2/4/6 сцен и тумблера субтитров; **немые сцены
  глушатся на уровне клипа; финал несёт bt709; голоса сшиты acrossfade (не
  adelay+amix)**.
- `persist_storyboard`/`load_storyboard`: round-trip `VideoBrief` через JSONB
  (model_dump → model_validate) сохраняет каст/сцены/continuity.
- Обратная совместимость: правки `ProductionState`/графа B1 не ломают тесты
  фундамента и B1.
- E2E вручную на нише Авто-Сервис: approved-раскадровка → реальный ffmpeg-прогон
  → черновик в review (реальный ffmpeg только здесь).

## Объём и разрез на планы реализации

Один дизайн, **два плана** (по границе Генератор/Монтаж — выбор из брейншторма):

- **План B2a — Генератор:** таблица `storyboards` + миграция; `persist_storyboard`
  (довесок к B1); `load_storyboard`; `generate_voices`; `ensure_ref_frames`;
  `generate_scene_frames` (Nano Pro); `generate_videos` (развилка Avatar/text-to-
  video + ffmpeg last-frame); `generate_music`; конфиг моделей.
- **План B2b — Монтаж:** `assembler.py` (обобщённый ffmpeg-конвейер: xfade/
  acrossfade, клип-глушение немых, bt709, ducking, SFX-синтез, ASS-субтитры);
  `assemble_node`; `qa_brightness_node`; `persist_prompts`; `persist_draft`;
  сборка полного графа B2 (`production_b2_graph`) + `run()`.

Каждый план тестируется и мержится отдельно.

## Что НЕ входит (бэклог)

- Human-gate UI/CLI (апрув `draft→approved`, ручной запуск B2) — отдельный этап.
- Обновление рейтингов `prompt_library` по метрикам (петля обучения) — ждёт
  реального фидбэка.
- Автосбор метрик с площадок (Instagram/TikTok) — как в системной спеке.
- Параллельная генерация сцен (asyncio.gather) — точечная оптимизация, если N
  сцен станет узким местом. **Самый дешёвый выигрыш: `generate_music` не зависит
  от видео/кадров — его можно гнать параллельно `generate_voices`** (сейчас идёт
  последним и ждёт всю видео-цепочку зря).
- **SFX-профиль в конфиг ниши** — сейчас один дефолтный notify-тон
  (`1568+2093Hz`); для другой ниши SFX иной (звонок телефона, кассовый аппарат).
  Вынести профиль в конфиг ниши, когда ниш с разными SFX станет больше одной.
- **Оценка `duration_sec` говорящих сцен по длине реплики (~15 симв/сек) в
  Режиссёре B1** — *затрагивает готовый B1* (bump версии промпта). Пока assembler
  доверяет `ffprobe` и рассинхрон план/факт не болит — откладываем.
- **Реквизит-инвариант ниши `VideoBrief.props_invariant`** (марка/цвет авто, тип
  помещения) в каждый scene-промпт — *затрагивает схему B1*. Всплыло в R&D:
  чёрная Мазда в s4b, не-чёрная в s3 → перегенерация. Сейчас continuity только
  про last-frame; общий реквизит — будущее улучшение консистентности.

## Открытые вопросы (не блокируют старт)

- Точный идентификатор Suno в KIE (market 403'ит) — уточнить перед первым
  прогоном музыки; на дизайн/код не влияет (model — параметр конфига).
- TTS-провайдер по умолчанию (ElevenLabs vs альтернатива) — параметр настроек,
  решается на этапе плана B2a.
