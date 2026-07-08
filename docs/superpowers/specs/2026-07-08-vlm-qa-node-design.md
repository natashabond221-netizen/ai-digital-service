# VLM-QA-узел: авто-отбраковка и retry артефактных клипов

**Дата:** 2026-07-08
**Ветка:** `fix/video-artifacts` (worktree `.worktrees/video-artifacts`, от `main`)
**Изоляция:** параллельная сессия (Сценарист) работает в основном дереве на `fix/b1-director-e2e`, зона `production_graph`/`director_prompts`. Эта фича — только зона `generator_graph`. Пересечение только на merge, каждая ветка от `main`.

## Проблема

Немые text-to-video сцены (veo/seedance через KIE) периодически выходят с артефактами: морфинг, лишние конечности/пальцы, «плывущий» персонаж, фликер. Сейчас пайплайн ловит только чёрный кадр (`qa_brightness_node`) — визуальные артефакты проходят насквозь и попадают в финальный ролик. Нужен автоматический гейт: оценить клип → забраковать → перегенерировать → взять лучший дубль.

Исследование (deep-research, 2026-07-08) показало: turnkey-петли «оценил → отбраковал → перегенерил» в популярных проектах нет; сильнейшие механизмы — reward-модели (Kling VideoReward) и детекторы (DVAR: кадры на пиках оптического потока → MLLM классифицирует 10 категорий артефактов). Судью можно собрать на текущем стеке через свой LLM-роутер.

## Что уже есть в коде (не переделываем)

- **ViMax-continuity** — `generate_videos_node` уже берёт last-frame предыдущей НЕМОЙ сцены как стартовый кадр ([media_nodes.py:255-267]). Рекомендация «умный reference-кадр» частично закрыта.
- **QA-паттерн** — `qa_brightness_node` ([assembly_nodes.py:153]): probe метрики → append в `errors` → graceful. VLM-QA строится по этому же образцу.
- **Прозрачный payload** — `KieClient.create_and_wait(input=dict)` пробрасывает `input` дословно; `seed` добавляется в payload тривиально (если провайдер его берёт — R&D-риск, см. ниже).

## Архитектура

### Граф (generator_graph.py)

Новый узел `qa_scene_node` между `generate_videos` и `generate_music`, с условным обратным ребром:

```
generate_scene_frames → generate_videos → qa_scene ─┬─(retry)→ generate_videos (только бракованные)
                                                     └─────────→ generate_music → …
```

Правятся **оба** билдера: `_build_graph` (короткий `run()`) и `_build_full_graph` (`run_full()` с монтажом).

Развилка — чистая функция `_route_after_qa(state) -> "generate_videos" | "generate_music"`:
- есть сцены с `verdict=="reject"` И `qa_retry_budget > 0` И у сцены `attempt < QA_MAX_ATTEMPTS_PER_SCENE` → `"generate_videos"` (кладёт индексы в `retry_indices`, декрементит бюджет);
- иначе → `"generate_music"`.

### Состояние (GeneratorState, media_state.py)

Новые поля:
- `scene_scores: list[dict]` — `[{index, take, score: 0-10, verdict: "ok"|"reject", reasons: [...], path}]`, копится по дублям.
- `qa_retry_budget: int` — глобальный остаток перегенераций на ролик.
- `retry_indices: list[int]` — какие сцены перегенерировать (пусто на первом проходе → генерим всё).
- `scene_attempts: dict[int, int]` — попыток на сцену.

### VLM-судья

**Извлечение кадров** — новый ffmpeg-хелпер `extract_frames(path, n) -> list[Path]` (по образцу `_probe_yavg` из assembly_nodes, но живёт в `qa_judge.py` — `assembly_nodes.py` не правим ради этого). `QA_FRAMES_PER_SCENE` (=3) кадра со смещением к движению — 0.1s / середина / T−0.2s. Артефакты виднее на переходах, не на статике. Кадры → base64.

**Опрос** — модуль `qa_judge.py`, функция:
```python
async def judge_scene(frames_b64: list[str], *, router, scene_desc: str) -> dict
```
Один vision-вызов через `router.acomplete(images=[...])`. Строгий JSON-ответ:
```json
{"score": 0-10, "verdict": "ok"|"reject", "reasons": ["лишний палец на кадре 2", "морфинг лица"]}
```
Промпт калибрует на DVAR-таксономию: деформация/морфинг, лишние конечности/пальцы, фликер, «плывущий» персонаж. `score < QA_SCORE_THRESHOLD` (=6) → `reject`.

**Инъектируемость** — узел получает `judge=judge_scene` (как `probe_yavg=`), тестируется изолированно.

**Graceful** — судья упал / не-JSON / vision-цепочка исчерпана → warning + сцена трактуется как `ok`. Артефакт-QA не роняет пайплайн (канон `qa_brightness`).

**Scope судьи** — только НЕМЫЕ text-to-video сцены. Говорящие (avatar/Kling) не оцениваются: липсинк — отдельный домен, морфинг фона там редок, перегенерация дороже.

### Retry-петля

**Варьирование:** на retry сцены payload получает `seed = base_seed + attempt` (base_seed детерминирован от `storyboard_id + index` → воспроизводимость).
**Страховка от игнора seed:** если новый дубль дал тот же score (± дельта) — следующая попытка добавляет микро-джиттер в промпт (`", clean anatomy, stable motion, no distortion"`). Петля не крутит вхолостую, даже если KIE не берёт seed.

**Двухуровневый guard:**
- `qa_retry_budget` — глобально на ролик (старт `QA_RETRY_BUDGET`=4).
- `scene_attempts[i]` — не более `QA_MAX_ATTEMPTS_PER_SCENE`=2 на сцену.

**Выбор лучшего дубля** (защита от деградации): дубли сохраняются с суффиксом `scene_{i}_take{attempt}.mp4`, score каждого — в `scene_scores`. При финализации сцены в `scene_videos` кладётся дубль с **максимальным score**, не последний.

**Аудит при исчерпании:** в `errors` — `f"qa[{i}]: принят дубль take{k} score={s} после {n} попыток (порог не достигнут)"`. Человек в Inbox видит «лучший из плохих» (human-in-the-loop).

### Расширение llm_router (backend/core/llm_router.py)

Строго аддитивно, обратно совместимо:
- `acomplete(..., images: list[str] | None = None)`. `images=None` → поведение не меняется (нулевая регрессия). `images=[base64,...]` → последнее user-сообщение становится мультимодальным контент-массивом (`{type:"image_url", image_url:{url:"data:image/png;base64,..."}}`), формат понимают и OpenRouter, и LiteLLM.
- Новый task_type `"vision"` в `_build_chains()`: `gemini-2.5-flash → claude-sonnet-4.5` (оба мультимодальные, живые на OpenRouter). Идёт через CF-прокси (`OPENROUTER_BASE_URL`), обход ТСПУ.
- Yandex-модели в `"vision"`-цепочку НЕ добавляются (vision не умеют).

## Конфигурация

| Настройка | Дефолт | Смысл |
|---|---|---|
| `QA_ENABLED` | `True` | Мастер-выключатель; `False` → узел проходит насквозь (безопасный откат). |
| `QA_SCORE_THRESHOLD` | `6` | Ниже → `reject`. |
| `QA_RETRY_BUDGET` | `4` | Глобальный лимит перегенераций на ролик. |
| `QA_MAX_ATTEMPTS_PER_SCENE` | `2` | Лимит попыток на сцену. |
| `QA_FRAMES_PER_SCENE` | `3` | Кадров на оценку. |
| `QA_VISION_TASK` | `"vision"` | task_type роутера для судьи. |

## Тестирование (TDD — тест до реализации, всё на моках)

1. `qa_judge` парсит валидный JSON; не-JSON → graceful `ok`.
2. `_route_after_qa`: браки+бюджет → `generate_videos`; браки без бюджета → `generate_music`; всё ок → `generate_music`; сцена исчерпала `attempt` → не идёт в retry.
3. Выбор лучшего дубля: take0=5, take1=4 → финал take0.
4. `generate_videos` с `retry_indices=[2]` трогает только сцену 2, остальные `scene_videos` нетронуты.
5. `router.acomplete(images=[...])` собирает мультимодальный payload; `images=None` → старое поведение (регресс-тест).
6. Vision-цепочка исчерпана → узел возвращает сцену `ok`, ролик не падает.
7. E2E-smoke: мок-судья бракует сцену 1 раз → happy path с одним retry, ролик собран.

## Критерии успеха

- ✅ Все 7 тестов зелёные.
- ✅ `QA_ENABLED=False` → пайплайн ведёт себя ровно как сейчас (нулевая регрессия).
- ✅ Существующие тесты фабрики и роутера остаются зелёными.
- ✅ Немой ролик с искусственно `reject`-сценой → петля делает retry и финализирует лучший дубль, `errors` содержит аудит-запись.

## Вне scope (YAGNI)

- QA для говорящих/avatar-сцен.
- Авто-чистка `_take`-файлов (оставляем для отладки; `media/` в .gitignore).
- UI-визуализация score в Inbox.
- Тюнинг реального промпта судьи на живых клипах — R&D-итерация после merge.

## Открытый R&D-риск

Принимает ли veo/seedance на KIE параметр `seed` — не проверено. Если игнорируется, retry опирается на микро-джиттер промпта (заложено). Проверяется отдельным R&D-прогоном, не блокирует реализацию (петля деградирует gracefully).

## Затрагиваемые файлы

`generator_graph.py`, `media_nodes.py`, `media_state.py`, новый `qa_judge.py`, конфиг фабрики, `backend/core/llm_router.py`, тесты. `assembly_nodes.py` не правим (ffmpeg-извлечение кадров живёт в `qa_judge.py`). Сценарист эти файлы не трогает.
