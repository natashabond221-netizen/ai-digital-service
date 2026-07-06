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
   доказанный ручной пайплайн `media/reels_demo/assemble_reel.sh` (видео KIE +
   отдельные voice-дорожки + фон-музыка + SFX), а не гипотеза «один вызов Grok».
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
  load_storyboard → ensure_ref_frames → generate_videos
                  → generate_voices → generate_music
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
├ provider: str(64)             # целевой провайдер сцен (grok | kling | seedance)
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

**`provider`/`subtitles_enabled` продублированы в колонки** (хотя есть и внутри
`brief`), чтобы B2a читал/фильтровал их без разворачивания JSONB.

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

**Довесок к `ProductionState`:**
```
storyboard_id: str | None
ref_frames: dict[str, str]      # role → путь к reference-кадру каста
scene_videos: list[dict]        # [{index, path|None, task_id, status}]
scene_voices: list[dict]        # [{index, path|None}] — только сцены с dialogue
music_path: str | None
final_video_path: str | None
draft_id: str | None
```

**1. `load_storyboard_node`** (sync, БД) — читает approved-раскадровку (по
`storyboard_id` или первую approved ниши), `model_validate → brief`,
восстанавливает `scene_prompts`, `provider`, `subtitles_enabled`; переводит
`approved→in_production`. **Фатал** если approved нет (нечего производить).

**2. `ensure_ref_frames_node`** (async, KIE nano-banana) — по каждому персонажу
`cast` генерит «паспортное фото» (first-frame reference) из `appearance`, если у
героя ещё нет `ref_image_path`; сохраняет в `content_heroes.ref_image_path` для
переиспользования. **Graceful**: нет кадра → сцена генерится без reference (по
толстому промпту).

**3. `generate_videos_node`** (async, KIE video + ffmpeg) — по каждой сцене:
`scene_prompts[i].provider_prompt` → `KieClient.create_and_wait(model=<provider>,
...)` → mp4. Где `is_continuity=True` — **извлекает последний кадр предыдущего
mp4 через ffmpeg** и подаёт в KIE как стартовый image-input (полноценный
ViMax-механизм непрерывности last-frame→first-frame). **Graceful** посценно:
упавшая сцена → `path=None, status='failed'`, монтаж соберёт из уцелевших.

**4. `generate_voices_node`** (async, TTS) — только по сценам с `dialogue`:
voice-дорожка (TTS-провайдер/голос — параметр настроек, дефолт ElevenLabs, ср.
`media/tts_test/eleven_v3.mp3`). **Graceful**: нет голоса → сцена со звуком видео/
тишиной.

**5. `generate_music_node`** (async, KIE→Suno) — фоновая музыка под
настроение/хронометраж через `KieClient.create_and_wait(model=KIE_MUSIC_MODEL,
...)`. Промпт музыки собирается из `style_preset` + `niche` (адаптивно).
**Graceful**: нет музыки → ролик без фона.

**Модели/провайдеры — в конфиг, не хардкод** (CLAUDE.md): `KIE_REF_MODEL`,
`KIE_MUSIC_MODEL`, TTS-провайдер/голос; видео-модель — из `storyboard.provider`.

> **Проверяемое предположение (Suno):** `kie.ai/market` отдаёт 403 из
> автоматики — точный идентификатор Suno не подтверждён на этапе дизайна.
> `KIE_MUSIC_MODEL` кладём в конфиг с пометкой «уточнить идентификатор на
> kie.ai/market перед прогоном». Если Suno в KIE нет — меняется только
> конфиг/отдельный клиент, узел `generate_music_node` не трогаем (клиент
> «тупой»: model — параметр).

**Порядок B2a:** `load_storyboard → ensure_ref_frames → generate_videos →
generate_voices → generate_music`. Все после `load_storyboard` — graceful;
`load_storyboard` — фатал.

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
- **Голос:** сцены с `dialogue` → voice-дорожка на тайминг сцены; без dialogue →
  звук видео/тишина.
- **Фон-музыка (Suno):** `sidechaincompress` (ducking — музыка приглушается под
  речь), **отдельным проходом** (урок скрипта: надёжнее).
- **SFX:** сцены с `scene.sfx` → notify-звук с `adelay` на **вычисленный** offset
  начала сцены (обобщение хардкод-offset'ов скрипта).
- **Субтитры (тумблер):** `subtitles_enabled=True` → ASS из `subtitle_ru` по
  таймингам сцен, прожиг; иначе шаг пропускается.

**Узлы B2b:**

**1. `assemble_node`** (sync, ffmpeg через subprocess) — собирает финальный mp4
из `scene_videos` (уцелевших), `scene_voices`, `music_path`. Провал ffmpeg —
**фатал** (без ролика нет черновика), но с деградацией: часть сцен `path=None` →
собираем из оставшихся, пишем в errors.

**2. `persist_prompts_node`** (sync, БД) — `provider_prompt` каждой **снятой**
сцены → в `prompt_library` (provider, scene_type, prompt_template, rating=0,
example_result=путь). Наполняет few-shot для будущих прогонов B1. **Graceful**.
Обновление рейтингов по метрикам — **отдельный этап** (фидбэк собирается вручную
позже; в B2 не входит).

**3. `persist_draft_node`** (sync, БД) — создаёт `content_drafts`
(video_path=final, status=review, errors, kie_task_ids), проставляет
`storyboards.draft_id` и `status='produced'`. Переиспользует существующую
`ContentDraft`.

**Порядок B2b:** `assemble → persist_prompts → persist_draft → END`.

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
  голос только для сцен с dialogue; continuity прокидывает last-frame; музыка
  graceful.
- **`assembler.py` — юнит-тест на ПОСТРОЕНИЕ ffmpeg-команды** (детерминированная
  строка), НЕ запуск бинарника: корректность offset'ов, числа входов,
  ducking-цепочки, ASS-прожига для 2/4/6 сцен и тумблера субтитров.
- `persist_storyboard`/`load_storyboard`: round-trip `VideoBrief` через JSONB
  (model_dump → model_validate) сохраняет каст/сцены/continuity.
- Обратная совместимость: правки `ProductionState`/графа B1 не ломают тесты
  фундамента и B1.
- E2E вручную на нише Авто-Сервис: approved-раскадровка → реальный ffmpeg-прогон
  → черновик в review (реальный ffmpeg только здесь).

## Объём и разрез на планы реализации

Один дизайн, **два плана** (по границе Генератор/Монтаж — выбор из брейншторма):

- **План B2a — Генератор:** таблица `storyboards` + миграция; `persist_storyboard`
  (довесок к B1); `load_storyboard`; `ensure_ref_frames`; `generate_videos`
  (+ffmpeg last-frame); `generate_voices`; `generate_music`; конфиг моделей.
- **План B2b — Монтаж:** `assembler.py` (обобщённый ffmpeg-конвейер);
  `assemble_node`; `persist_prompts`; `persist_draft`; сборка полного графа B2
  (`production_b2_graph`) + `run()`.

Каждый план тестируется и мержится отдельно.

## Что НЕ входит (бэклог)

- Human-gate UI/CLI (апрув `draft→approved`, ручной запуск B2) — отдельный этап.
- Обновление рейтингов `prompt_library` по метрикам (петля обучения) — ждёт
  реального фидбэка.
- Автосбор метрик с площадок (Instagram/TikTok) — как в системной спеке.
- Параллельная генерация сцен (asyncio.gather) — точечная оптимизация, если N
  сцен станет узким местом.

## Открытые вопросы (не блокируют старт)

- Точный идентификатор Suno в KIE (market 403'ит) — уточнить перед первым
  прогоном музыки; на дизайн/код не влияет (model — параметр конфига).
- TTS-провайдер по умолчанию (ElevenLabs vs альтернатива) — параметр настроек,
  решается на этапе плана B2a.
