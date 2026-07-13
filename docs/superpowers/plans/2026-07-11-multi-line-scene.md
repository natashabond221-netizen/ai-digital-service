# Multi-line scene Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Сцена несёт список реплик (`lines: list[Line]`) вместо одной `dialogue`; голос и липсинк выбираются по говорящему, закадровый AI-ассистент озвучивается бренд-голосом и накладывается voice-over поверх видео.

**Architecture:** Замена `Scene.dialogue: str` → `Scene.lines: list[Line]` с graceful-чтением старого формата через Pydantic `model_validator`. Медиа-узлы выбирают голос по роли реплики, липсинк — только для единственной on_screen-реплики (Kling Avatar), закадровые реплики накладываются overlay в монтаже. Аудио-QA адаптируется под per-line сверку, retry остаётся по индексу сцены.

**Tech Stack:** Python 3, Pydantic v2, LangGraph, ffmpeg (assembler-команды), pytest.

## Global Constraints

- **Спека:** `docs/superpowers/specs/2026-07-11-multi-line-scene-design.md` (коммит `0d1f30b`) — источник истины.
- **Инвариант:** в сцене **не более одной** `on_screen`-реплики (предел Kling Avatar).
- **Служебная роль:** `ASSISTANT_ROLE = "assistant"` — закадровый AI-голос; допустима только при `on_screen=False`.
- **Бренд-голос:** `ASSISTANT_VOICE_ID` — ИМЯ из выверенного каталога ElevenLabs v3 (НЕ hex-id, иначе 422).
- **НЕ трогать:** `voice_casting.py`, VLM-QA (`qa_scene_node`), Kling/TTS-контракты, `stt_client.py`, сигнатуру `judge_voice`, порядок узлов графа и роутеры retry.
- **Дисциплина CLAUDE.md:** типизация, docstrings Google-style, try-except на сеть, хирургичные правки. При 403 workers.dev — ТСПУ, не баг.
- **Регресс:** существующие тесты `test_b2a_*`, `test_audio_qa_*`, `test_factory_*` должны остаться зелёными.
- **Команда pytest:** запуск из корня worktree; venv проекта.

---

### Task 1: Модель Line и Scene.lines с graceful-чтением

**Files:**
- Modify: `backend/agents/content/factory/schemas.py`
- Test: `tests/test_factory_schemas.py`

**Interfaces:**
- Produces:
  - `class Line(BaseModel)` с полями `role: str`, `text: str`, `on_screen: bool = True`.
  - `ASSISTANT_ROLE: str = "assistant"` (модульная константа в schemas.py).
  - `Scene.lines: list[Line]` (заменяет `Scene.dialogue`).
  - `Scene` `model_validator(mode="before")` `_migrate_dialogue`: старый `dialogue` → одна `Line`.

- [ ] **Step 1: Написать падающие тесты**

Добавить в `tests/test_factory_schemas.py`:

```python
from backend.agents.content.factory.schemas import Line, Scene, ASSISTANT_ROLE


def _scene_kwargs(**over):
    base = dict(index=0, visual_desc="в кадре мастер", motion="наезд",
                shot_type="средний", duration_sec=2.5)
    base.update(over)
    return base


def test_line_defaults_on_screen_true():
    line = Line(role="мастер", text="Привет")
    assert line.on_screen is True


def test_scene_lines_default_empty():
    sc = Scene(**_scene_kwargs())
    assert sc.lines == []


def test_scene_migrates_legacy_dialogue_with_cast():
    # старый storyboard: dialogue + непустой каст → одна on_screen-реплика человека
    sc = Scene(**_scene_kwargs(dialogue="Записал вас на десять",
                               cast_in_scene=["мастер"]))
    assert len(sc.lines) == 1
    assert sc.lines[0].role == "мастер"
    assert sc.lines[0].text == "Записал вас на десять"
    assert sc.lines[0].on_screen is True


def test_scene_migrates_legacy_dialogue_empty_cast_to_assistant():
    # старый storyboard: dialogue без каста → закадровый ассистент (не спорит с валидатором)
    sc = Scene(**_scene_kwargs(dialogue="Готово", cast_in_scene=[]))
    assert len(sc.lines) == 1
    assert sc.lines[0].role == ASSISTANT_ROLE
    assert sc.lines[0].on_screen is False


def test_scene_lines_win_over_legacy_dialogue():
    # если явно передан lines — legacy dialogue игнорируется
    sc = Scene(**_scene_kwargs(dialogue="старое",
                               lines=[{"role": "мастер", "text": "новое", "on_screen": True}]))
    assert [l.text for l in sc.lines] == ["новое"]
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_factory_schemas.py -k "line or migrat or lines" -v`
Expected: FAIL — `ImportError: cannot import name 'Line'` / `Scene has no field lines`.

- [ ] **Step 3: Реализовать Line, ASSISTANT_ROLE, Scene.lines, миграцию**

В `schemas.py` заменить импорт и добавить модель. Импорт:

```python
from pydantic import BaseModel, Field, model_validator
```

Добавить перед классом `Scene` (после `HeroProfile`):

```python
ASSISTANT_ROLE = "assistant"
"""Служебная роль закадрового AI-ассистента (voice-over бренд-голосом)."""


class Line(BaseModel):
    """Одна реплика сцены — кто, что и в кадре ли говорящий.

    Attributes:
        role: роль говорящего. Для on_screen обязана быть в cast_in_scene сцены;
            для закадрового AI-ассистента — служебная ASSISTANT_ROLE.
        text: текст реплики (RU) для TTS.
        on_screen: True — говорящий в кадре (Kling Avatar, липсинк, голос по его
            полу из каста); False — закадровый голос (voice-over поверх видео).
    """

    role: str
    text: str
    on_screen: bool = True
```

В классе `Scene`: удалить строку `dialogue: str | None = None`, добавить
`lines: list[Line] = Field(default_factory=list)`. Обновить docstring-строку про
`dialogue` на `lines`. Добавить валидатор В КЛАСС Scene:

```python
    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_dialogue(cls, data):
        """Graceful-чтение старого формата: dialogue → одна Line.

        Старые storyboard в БД (JSONB) несут dialogue. Если lines не заданы, а
        dialogue есть — конвертируем: непустой каст → человек в кадре (on_screen);
        пустой каст → закадровый ассистент (согласовано с валидатором).
        """
        if not isinstance(data, dict):
            return data
        if data.get("lines"):
            return data
        dialogue = data.get("dialogue")
        if not dialogue:
            return data
        cast = data.get("cast_in_scene") or []
        if cast:
            data["lines"] = [{"role": cast[0], "text": dialogue, "on_screen": True}]
        else:
            data["lines"] = [{"role": ASSISTANT_ROLE, "text": dialogue, "on_screen": False}]
        return data
```

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_factory_schemas.py -v`
Expected: PASS (все, включая новые).

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/schemas.py tests/test_factory_schemas.py
git commit -m "feat(factory): Scene.lines вместо dialogue + graceful-чтение старого формата"
```

---

### Task 2: Валидатор lines (инвариант ≤1 on_screen, роли)

**Files:**
- Modify: `backend/agents/content/factory/validation.py:36-57`
- Test: `tests/test_factory_validation.py`

**Interfaces:**
- Consumes: `Scene.lines`, `Line`, `ASSISTANT_ROLE` (Task 1).
- Produces: расширенный `validate_brief` — новые правила для `lines`.

- [ ] **Step 1: Написать падающие тесты**

Добавить в `tests/test_factory_validation.py` (использовать существующие фабрики брифа
в файле; если их нет — минимальный конструктор ниже):

```python
from backend.agents.content.factory.schemas import (
    HeroProfile, Line, Scene, VideoBrief, ASSISTANT_ROLE,
)
from backend.agents.content.factory.validation import validate_brief


def _hero(role):
    return HeroProfile(name=role.title(), appearance="x" * 30, role=role)


def _brief(scenes, cast):
    return VideoBrief(niche="auto", topic="t", hero=cast[0], world="w",
                      style_preset="cinematic", cast=cast, scenes=scenes)


def _scene(lines, cast_in_scene, index=0):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="средний",
                 duration_sec=2.0, cast_in_scene=cast_in_scene, lines=lines)


def test_two_on_screen_lines_rejected():
    cast = [_hero("мастер"), _hero("клиент")]
    sc = _scene([Line(role="мастер", text="а", on_screen=True),
                 Line(role="клиент", text="б", on_screen=True)],
                cast_in_scene=["мастер", "клиент"])
    errors = validate_brief(_brief([sc], cast))
    assert any("on_screen" in e.lower() for e in errors)


def test_on_screen_role_must_be_in_cast_in_scene():
    cast = [_hero("мастер"), _hero("клиент")]
    sc = _scene([Line(role="клиент", text="а", on_screen=True)],
                cast_in_scene=["мастер"])  # клиент говорит, но его нет в кадре
    errors = validate_brief(_brief([sc], cast))
    assert any("клиент" in e for e in errors)


def test_assistant_on_screen_rejected():
    cast = [_hero("мастер")]
    sc = _scene([Line(role=ASSISTANT_ROLE, text="а", on_screen=True)],
                cast_in_scene=["мастер"])
    errors = validate_brief(_brief([sc], cast))
    assert any(ASSISTANT_ROLE in e for e in errors)


def test_valid_mixed_scene_passes():
    cast = [_hero("клиент")]
    sc = _scene([Line(role=ASSISTANT_ROLE, text="Записал", on_screen=False),
                 Line(role="клиент", text="Спасибо", on_screen=True)],
                cast_in_scene=["клиент"])
    errors = validate_brief(_brief([sc], cast))
    assert errors == []
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_factory_validation.py -k "on_screen or assistant or mixed" -v`
Expected: FAIL (правил ещё нет — ошибки не появляются / появляются лишние).

- [ ] **Step 3: Реализовать проверки в validate_brief**

В `validation.py` внутри цикла `for pos, sc in enumerate(scenes):` (перед блоком
`total = ...`) добавить проверки lines:

```python
        on_screen = [ln for ln in sc.lines if ln.on_screen]
        if len(on_screen) > 1:
            errors.append(
                f"сцена {pos}: более одной on_screen-реплики ({len(on_screen)}) — "
                f"Kling Avatar делает липсинк только одному лицу")
        for ln in sc.lines:
            if ln.role == ASSISTANT_ROLE:
                if ln.on_screen:
                    errors.append(
                        f"сцена {pos}: роль '{ASSISTANT_ROLE}' допустима только "
                        f"закадром (on_screen=False)")
                continue
            if ln.on_screen and ln.role not in sc.cast_in_scene:
                errors.append(
                    f"сцена {pos}: on_screen-реплика роли '{ln.role}' отсутствует "
                    f"в cast_in_scene {sc.cast_in_scene}")
```

Добавить импорт в начало `validation.py`:

```python
from backend.agents.content.factory.schemas import ASSISTANT_ROLE, VideoBrief
```

(в файле уже импортируется `VideoBrief` — дополнить `ASSISTANT_ROLE` в тот же import).

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_factory_validation.py -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/validation.py tests/test_factory_validation.py
git commit -m "feat(factory): валидатор lines — ≤1 on_screen, роли, assistant только закадром"
```

---

### Task 3: Разметка lines в промпте Режиссёра

**Files:**
- Modify: `backend/agents/content/factory/director_prompts.py:11-96`
- Test: `tests/test_director_with_script.py`

**Interfaces:**
- Consumes: `Line`, `ASSISTANT_ROLE` (Task 1).
- Produces: `DIRECTOR_SYSTEM_PROMPT` и `build_director_prompt` учат заполнять `lines`.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_director_with_script.py`:

```python
from backend.agents.content.factory.director_prompts import (
    DIRECTOR_SYSTEM_PROMPT,
)


def test_system_prompt_describes_lines_not_dialogue():
    p = DIRECTOR_SYSTEM_PROMPT
    assert '"lines"' in p or "lines (" in p
    assert "on_screen" in p
    assert "assistant" in p  # закадровый ассистент упомянут
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_director_with_script.py -k lines -v`
Expected: FAIL — в промпте пока `dialogue`, не `lines`.

- [ ] **Step 3: Обновить системный промпт и user-промпт**

В `director_prompts.py` в `DIRECTOR_SYSTEM_PROMPT` заменить строки про `dialogue`
(строки ~26-27 и пример ~41) на описание `lines`. Заменить блок описания реплики:

```python
    "- lines (массив объектов): реплики сцены ПО ПОРЯДКУ звучания. Каждая — "
    "{\"role\": <роль>, \"text\": <реплика RU одной строкой>, \"on_screen\": <bool>}. "
    "role человека в кадре — ДОСЛОВНО из труппы; его реплика on_screen=true. "
    "Если по сюжету отвечает голосовой AI-ассистент (из телефона/колонки/закадром) — "
    "{\"role\": \"assistant\", \"text\": \"...\", \"on_screen\": false}. "
    "НЕ БОЛЕЕ ОДНОЙ реплики с on_screen=true в сцене. Немая сцена — lines: [];\n"
```

Заменить пример сцены (строки ~37-42) на:

```python
    "Пример одной валидной сцены:\n"
    "{\"index\": 0, \"visual_desc\": \"мастер у машины смотрит в планшет\", "
    "\"motion\": \"медленный наезд камеры\", \"shot_type\": \"средний\", "
    "\"duration_sec\": 2.5, \"cast_in_scene\": [\"мастер\"], "
    "\"lines\": [{\"role\": \"мастер\", \"text\": \"Записал вас на десять утра\", "
    "\"on_screen\": true}], \"subtitle_ru\": \"Записал на 10:00\", "
    "\"sfx\": null, \"continuity_from_prev\": false, \"last_frame_desc\": \"мастер берёт планшет\"}\n"
```

В `build_director_prompt` (строки ~81-85, script-блок) заменить строку
`"Реплики бетов бери в dialogue сцен ДОСЛОВНО..."` на:

```python
            f"Реплики бетов клади в lines сцен ДОСЛОВНО (роль говорящего + on_screen). "
            f"Держи тон и посыл.\n"
```

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_director_with_script.py -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/director_prompts.py tests/test_director_with_script.py
git commit -m "feat(factory): Режиссёр размечает lines (role+on_screen) вместо dialogue"
```

---

### Task 4: ASSISTANT_VOICE_ID в конфиге

**Files:**
- Modify: `backend/agents/content/factory/media_config.py:57` (после `VOICE_FALLBACK`)
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Produces: `cfg.ASSISTANT_VOICE_ID: str` — имя голоса из каталога.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_b2a_media_nodes.py`:

```python
from backend.agents.content.factory import media_config as cfg


def test_assistant_voice_id_is_catalog_name():
    # бренд-голос ассистента — ИМЯ из выверенного каталога, НЕ hex-id (иначе 422)
    all_names = {n for names in cfg.VOICE_CAST.values() for n in names}
    all_names.add(cfg.VOICE_FALLBACK)
    assert cfg.ASSISTANT_VOICE_ID in all_names
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_b2a_media_nodes.py -k assistant_voice -v`
Expected: FAIL — `AttributeError: module has no attribute 'ASSISTANT_VOICE_ID'`.

- [ ] **Step 3: Добавить константу**

В `media_config.py` сразу после строки `VOICE_FALLBACK = "River"` (строка 57):

```python
# Единый бренд-голос AI-ассистента для закадровых реплик (voice-over). Имя из
# выверенного каталога ElevenLabs v3 (probe 2026-07-10), НЕ hex-id (иначе 422).
# Adam — глубокий, зрелый мужской, читается «системно».
ASSISTANT_VOICE_ID = "Adam"
```

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_b2a_media_nodes.py -k assistant_voice -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_config.py tests/test_b2a_media_nodes.py
git commit -m "feat(factory): ASSISTANT_VOICE_ID — бренд-голос закадрового ассистента"
```

---

### Task 5: Озвучка per-line + форма scene_voices

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:76-119` (`generate_voices_node`)
- Modify: `backend/agents/content/factory/media_state.py:28` (комментарий формы)
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Consumes: `Scene.lines`, `Line`, `ASSISTANT_ROLE` (Task 1); `cfg.ASSISTANT_VOICE_ID` (Task 4).
- Produces: `scene_voices` формы `[{index, lines: [{role, on_screen, path|None}]}]`.
  Каждый элемент `lines[j]` соответствует `sc.lines[j]` по порядку.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_b2a_media_nodes.py`:

```python
import pytest
from backend.agents.content.factory import media_nodes
from backend.agents.content.factory.schemas import (
    HeroProfile, Line, Scene, VideoBrief, ASSISTANT_ROLE,
)


class _FakeTTS:
    """Фейковый KieClient: запоминает voice каждого вызова, отдаёт фиктивный url."""
    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, max_wait, poll_interval):
        voice = input["dialogue"][0]["voice"]
        self.calls.append(voice)
        return (f"http://x/{voice}.mp3", "task")


def _brief_one_scene(lines, cast):
    hero = cast[0]
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[h.role for h in cast if h.role != ASSISTANT_ROLE],
               lines=lines)
    return VideoBrief(niche="auto", topic="t", hero=hero, world="w",
                      style_preset="cinematic", cast=cast, scenes=[sc])


def _state(brief):
    return {"brief": brief, "niche": "auto", "errors": [],
            "scene_voices": [], "audio_retry_indices": []}


@pytest.mark.asyncio
async def test_voice_picked_by_speaker_not_first_in_cast(monkeypatch):
    # в кадре двое; говорит мастер (второй). Голос — мастера, НЕ девушки (первой)
    async def _no_download(url, dest):
        return None
    monkeypatch.setattr(media_nodes, "_download", _no_download)
    girl = HeroProfile(name="Аня", appearance="x" * 30, role="девушка", voice_id="Sarah")
    master = HeroProfile(name="Пётр", appearance="x" * 30, role="мастер", voice_id="Adam")
    lines = [Line(role="мастер", text="Готово", on_screen=True)]
    brief = _brief_one_scene(lines, [girl, master])
    brief.scenes[0].cast_in_scene = ["девушка", "мастер"]
    client = _FakeTTS()
    out = await media_nodes.generate_voices_node(_state(brief), client=client)
    assert client.calls == ["Adam"]  # голос мастера, не Sarah
    scene = out["scene_voices"][0]
    assert scene["index"] == 0
    assert scene["lines"][0]["role"] == "мастер"
    assert scene["lines"][0]["path"] is not None


@pytest.mark.asyncio
async def test_assistant_line_uses_brand_voice(monkeypatch):
    async def _no_download(url, dest):
        return None
    monkeypatch.setattr(media_nodes, "_download", _no_download)
    client = _FakeTTS()
    client_person = HeroProfile(name="Аня", appearance="x" * 30, role="клиент", voice_id="Sarah")
    lines = [Line(role=ASSISTANT_ROLE, text="Записал", on_screen=False),
             Line(role="клиент", text="Спасибо", on_screen=True)]
    brief = _brief_one_scene(lines, [client_person])
    out = await media_nodes.generate_voices_node(_state(brief), client=client)
    from backend.agents.content.factory import media_config as cfg
    assert client.calls == [cfg.ASSISTANT_VOICE_ID, "Sarah"]
    lns = out["scene_voices"][0]["lines"]
    assert lns[0]["on_screen"] is False and lns[0]["role"] == ASSISTANT_ROLE
    assert lns[1]["on_screen"] is True
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_b2a_media_nodes.py -k "speaker or brand_voice" -v`
Expected: FAIL — узел читает `sc.dialogue`, форма scene_voices старая.

- [ ] **Step 3: Переписать generate_voices_node**

Заменить тело `generate_voices_node` (`media_nodes.py:76-119`). Добавить хелпер выбора
голоса и построчную озвучку. Импорт `ASSISTANT_ROLE` в начало media_nodes.py:

```python
from backend.agents.content.factory.schemas import ASSISTANT_ROLE
```

Новое тело (сохранить сигнатуру, graceful, уважение `audio_retry_indices` по индексу сцены):

```python
async def generate_voices_node(state: GeneratorState, *, client) -> dict:
    """Озвучка реплик сцен (TTS). Первым из медиа: голос — вход Kling Avatar.

    Каждая реплика (Line) озвучивается своим голосом: закадровый ассистент —
    ASSISTANT_VOICE_ID, остальные — по роли из каста. Graceful построчно.
    Retry по индексу сцены (audio_retry_indices): перегенерим все реплики сцены.

    Args:
        state: стейт (brief со сценами, audio_retry_indices).
        client: KieClient (или совместимый TTS-клиент).

    Returns:
        dict со scene_voices [{index, lines: [{role, on_screen, path|None}]}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    retry_set = set(state.get("audio_retry_indices") or [])
    prev_voices = {v["index"]: v for v in state.get("scene_voices", [])}
    by_role = {h.role: h for h in brief.cast}
    for sc in brief.scenes:
        if retry_set and sc.index not in retry_set:
            voices.append(prev_voices.get(sc.index, {"index": sc.index, "lines": []}))
            continue
        line_results: list[dict] = []
        for li, ln in enumerate(sc.lines):
            if ln.role == ASSISTANT_ROLE:
                voice = cfg.ASSISTANT_VOICE_ID
            else:
                hero = by_role.get(ln.role)
                voice = hero.voice_id if (hero and hero.voice_id) else cfg.VOICE_FALLBACK
            try:
                url, _ = await client.create_and_wait(
                    model=cfg.TTS_MODEL,
                    input={"dialogue": [{"text": ln.text, "voice": voice}],
                           "language_code": cfg.TTS_LANGUAGE},
                    max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
                dest = cfg.MEDIA_DIR / state["niche"] / f"voice_{sc.index}_{li}.mp3"
                await _download(url, dest)
                path = str(dest)
            except Exception as e:  # noqa: BLE001 — graceful по дизайну
                logger.warning("voice scene {} line {} failed: {}", sc.index, li, e)
                errors.append(f"voice[{sc.index}.{li}]: {e}")
                path = None
            line_results.append({"role": ln.role, "on_screen": ln.on_screen, "path": path})
        voices.append({"index": sc.index, "lines": line_results})
    return {"scene_voices": voices, "errors": errors}
```

Обновить комментарий в `media_state.py:28`:

```python
    scene_voices: list[dict]  # [{index, lines:[{role,on_screen,path|None}]}] — по реплике
```

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_b2a_media_nodes.py -k "speaker or brand_voice" -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py backend/agents/content/factory/media_state.py tests/test_b2a_media_nodes.py
git commit -m "feat(factory): озвучка per-line — голос по роли реплики, ассистент бренд-голосом"
```

---

### Task 6: Липсинк по on_screen + voice-over ветка (generate_videos_node)

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:163-208` (`generate_scene_frames_node`)
- Modify: `backend/agents/content/factory/media_nodes.py:262-388` (`generate_videos_node`)
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Consumes: `Scene.lines`, `scene_voices` формы Task 5.
- Produces: `_on_screen_line(sc) -> Line | None` (хелпер); Kling Avatar использует аудио
  on_screen-реплики; scene_videos-запись как прежде `{index, path, task_id, status, muted}`.

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_b2a_media_nodes.py`:

```python
from backend.agents.content.factory.media_nodes import _on_screen_line


def test_on_screen_line_returns_the_single_speaker():
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=["клиент"],
               lines=[Line(role=ASSISTANT_ROLE, text="а", on_screen=False),
                      Line(role="клиент", text="б", on_screen=True)])
    ln = _on_screen_line(sc)
    assert ln is not None and ln.role == "клиент"


def test_on_screen_line_none_when_all_offscreen():
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=[],
               lines=[Line(role=ASSISTANT_ROLE, text="а", on_screen=False)])
    assert _on_screen_line(sc) is None
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_b2a_media_nodes.py -k on_screen_line -v`
Expected: FAIL — `ImportError: cannot import name '_on_screen_line'`.

- [ ] **Step 3: Добавить хелпер и переписать развилки**

В `media_nodes.py` добавить хелпер (рядом с `_by_index`):

```python
def _on_screen_line(sc) -> "Line | None":
    """Возвращает единственную on_screen-реплику сцены (или None).

    Инвариант валидатора гарантирует ≤1 такую реплику.
    """
    for ln in sc.lines:
        if ln.on_screen:
            return ln
    return None
```

Добавить импорт `Line` к существующему импорту схем в media_nodes.py:

```python
from backend.agents.content.factory.schemas import ASSISTANT_ROLE, Line
```

В `generate_scene_frames_node` заменить `if not sc.dialogue:` (строка ~187) на:

```python
        if _on_screen_line(sc) is None:
```

В `generate_videos_node` заменить строку определения `talking` (строка ~317):

```python
        talking = bool(sc.sung_on_screen) if is_music_clip else (_on_screen_line(sc) is not None)
```

В sales_reels-ветке (else, строки ~334-338) заменить выбор голоса на аудио on_screen-
реплики. Было:

```python
                else:
                    voice = _by_index(state["scene_voices"], sc.index)
                    if not (voice and voice["path"]):
                        raise RuntimeError("нет voice для avatar-сцены")
                    audio_url = await upload_file(voice["path"])
```

Стало:

```python
                else:
                    ln = _on_screen_line(sc)
                    sv = _by_index(state["scene_voices"], sc.index) or {}
                    on_line = next(
                        (r for r in sv.get("lines", []) if r["on_screen"]), None)
                    if not (on_line and on_line["path"]):
                        raise RuntimeError("нет voice для on_screen-реплики avatar-сцены")
                    audio_url = await upload_file(on_line["path"])
```

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_b2a_media_nodes.py -k on_screen_line -v`
Expected: PASS.

Run регресс медиа-узлов: `pytest tests/test_b2a_media_nodes.py tests/test_b2a_generator.py -v`
Expected: PASS (при падении старых — они опираются на `sc.dialogue`/старую форму
scene_voices; обновить их под lines в этом же шаге, НЕ ослабляя проверок).

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py tests/test_b2a_generator.py
git commit -m "feat(factory): липсинк по on_screen-реплике, кадр/видео развилка по lines"
```

---

### Task 7: Voice-over overlay в монтаже + freeze-tail

**Files:**
- Modify: `backend/agents/content/factory/assembler.py` (новая `build_voiceover_mix_cmd`)
- Modify: `backend/agents/content/factory/assembly_nodes.py:55-135` (`assemble_node`)
- Test: `tests/test_b2b_assembler.py`, `tests/test_b2b_assembly_nodes.py`

**Interfaces:**
- Consumes: `scene_voices` формы Task 5; `scene_starts`, `durations` (в assemble_node уже есть).
- Produces:
  - `build_voiceover_mix_cmd(video: str, vo_events: list[tuple[str, float]], dest: str) -> list[str]`
    — накладывает закадровые голоса (adelay по offset + amix, БЕЗ ducking).
  - `assemble_node` собирает `vo_events` из закадровых реплик и вставляет проход
    voice-over между concat и музыкой.

- [ ] **Step 1: Написать падающий тест assembler**

Добавить в `tests/test_b2b_assembler.py`:

```python
from backend.agents.content.factory.assembler import build_voiceover_mix_cmd


def test_voiceover_mix_delays_each_line_by_offset():
    cmd = build_voiceover_mix_cmd(
        "concat.mp4", [("vo0.mp3", 0.0), ("vo1.mp3", 1.5)], "out.mp4")
    joined = " ".join(cmd)
    assert "adelay=0|0" in joined       # первая реплика с начала
    assert "adelay=1500|1500" in joined  # вторая — через 1.5с
    assert "amix" in joined              # смешение с дорожкой видео
    assert cmd[0] == "ffmpeg"


def test_voiceover_mix_empty_is_passthrough_or_copy():
    # нет закадровых реплик — команда не падает (пустой список даёт copy видео)
    cmd = build_voiceover_mix_cmd("concat.mp4", [], "out.mp4")
    assert "concat.mp4" in cmd
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_b2b_assembler.py -k voiceover -v`
Expected: FAIL — `ImportError: cannot import name 'build_voiceover_mix_cmd'`.

- [ ] **Step 3: Реализовать build_voiceover_mix_cmd**

В `assembler.py` добавить функцию (после `build_music_overlay_cmd`):

```python
def build_voiceover_mix_cmd(
    video: str, vo_events: list[tuple[str, float]], dest: str,
) -> list[str]:
    """Накладывает закадровые (voice-over) реплики поверх собранного видео.

    Голос — основная смысловая дорожка, НЕ приглушается (в отличие от музыки).
    Каждая реплика задерживается на свой offset (adelay) и подмешивается к
    исходному звуку видео (amix, duration=longest — хвост голоса не обрезается).

    Args:
        video: склеенное видео+звук Avatar-сцен (из build_concat_cmd).
        vo_events: список (путь_voice, offset_сек) закадровых реплик.
        dest: финальный mp4.

    Returns:
        Список аргументов ffmpeg. Пустой vo_events → простое копирование видео.
    """
    if not vo_events:
        return ["ffmpeg", "-y", "-i", video, "-c", "copy",
                "-movflags", "+faststart", dest]
    inputs: list[str] = ["-i", video]
    for path, _ in vo_events:
        inputs += ["-i", path]
    parts: list[str] = []
    mix_labels = ["[0:a]"]
    for i, (_, off) in enumerate(vo_events):
        ms = int(off * 1000)
        idx = 1 + i  # голоса идут после видео(0)
        parts.append(f"[{idx}:a]adelay={ms}|{ms}[vo{i}]")
        mix_labels.append(f"[vo{i}]")
    parts.append("".join(mix_labels)
                 + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0[aout]")
    return [
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "; ".join(parts),
        "-map", "0:v", "-map", "[aout]",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart", dest,
    ]
```

- [ ] **Step 4: Запустить assembler-тест**

Run: `pytest tests/test_b2b_assembler.py -k voiceover -v`
Expected: PASS.

- [ ] **Step 5: Написать падающий тест assemble_node (voice-over проход)**

Добавить в `tests/test_b2b_assembly_nodes.py` тест, что при закадровых репликах
вызывается voice-over проход. Использовать существующий стиль файла (инъекция `run`).
Минимальный тест на сбор vo_events:

```python
from backend.agents.content.factory.assembly_nodes import _voiceover_events


def test_voiceover_events_collects_offscreen_lines():
    # scene_voices: сцена 0 с закадровой репликой и on_screen-репликой
    scene_voices = [{"index": 0, "lines": [
        {"role": "assistant", "on_screen": False, "path": "vo0.mp3"},
        {"role": "клиент", "on_screen": True, "path": "v0_1.mp3"},
    ]}]
    survived = [{"index": 0, "path": "scene0.mp4"}]
    scene_starts = [0.0]
    events = _voiceover_events(scene_voices, survived, scene_starts)
    # только закадровая идёт в overlay, с offset начала сцены
    assert events == [("vo0.mp3", 0.0)]
```

- [ ] **Step 6: Запустить — убедиться, что падает**

Run: `pytest tests/test_b2b_assembly_nodes.py -k voiceover_events -v`
Expected: FAIL — `ImportError: cannot import name '_voiceover_events'`.

- [ ] **Step 7: Реализовать _voiceover_events и проход в assemble_node**

В `assembly_nodes.py` добавить хелпер:

```python
def _voiceover_events(scene_voices, survived, scene_starts) -> list[tuple[str, float]]:
    """Собирает (путь_voice, offset_сек) закадровых реплик уцелевших сцен.

    on_screen-реплики НЕ включаются — их звук уже в Avatar-видео. Offset реплики =
    начало сцены в финале + сумма длительностей предыдущих реплик сцены.
    Длительности голосов заранее не пробируем — упрощение: закадровые реплики
    стартуют от начала сцены встык по порядку (offset начала сцены как база).

    Args:
        scene_voices: [{index, lines:[{role,on_screen,path}]}].
        survived: уцелевшие scene_videos [{index, path}].
        scene_starts: начала сцен во времени финала (по позиции в survived).

    Returns:
        Список (voice_path, offset_сек) для build_voiceover_mix_cmd.
    """
    by_index = {v["index"]: v for v in scene_voices}
    events: list[tuple[str, float]] = []
    for pos, sv_video in enumerate(survived):
        start = scene_starts[pos] if pos < len(scene_starts) else 0.0
        sv = by_index.get(sv_video["index"])
        if not sv:
            continue
        for ln in sv.get("lines", []):
            if not ln["on_screen"] and ln.get("path"):
                events.append((ln["path"], start))
    return events
```

В `assemble_node` вставить voice-over проход между concat (после строки
`current = concat_dest`) и музыкой. Найти блок `# 3) музыка` и перед ним добавить:

```python
    # 2.5) voice-over: закадровые реплики поверх видео (ДО музыки — музыка duck'ается
    # под весь голос). on_screen-реплики уже вшиты в Avatar-видео, их не накладываем.
    vo_events = _voiceover_events(state["scene_voices"], survived, scene_starts)
    if vo_events:
        vo_dest = str(workdir / "voiceover.mp4")
        run(asm.build_voiceover_mix_cmd(current, vo_events, vo_dest))
        current = vo_dest
```

(Убедиться, что `scene_starts` вычислен ДО этого блока — он считается в разделе музыки;
поднять вычисление `offs`/`scene_starts` выше voice-over-блока, СРАЗУ после concat.)

- [ ] **Step 8: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_b2b_assembly_nodes.py tests/test_b2b_assembler.py -v`
Expected: PASS.

- [ ] **Step 9: Коммит**

```bash
git add backend/agents/content/factory/assembler.py backend/agents/content/factory/assembly_nodes.py tests/test_b2b_assembler.py tests/test_b2b_assembly_nodes.py
git commit -m "feat(factory): voice-over overlay закадровых реплик поверх видео"
```

---

### Task 8: Адаптация audio_qa_node под per-line

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:490-541` (`audio_qa_node`)
- Test: `tests/test_audio_qa_node.py`

**Interfaces:**
- Consumes: `scene_voices` формы Task 5; `judge_voice(audio_path, expected_text, *, threshold)`
  (сигнатура НЕ меняется).
- Produces: `audio_qa_node` сверяет каждую реплику; retry по индексу сцены; `audio_scores`
  несёт per-line записи (`index`, `line_idx`, `expected`, `transcript`, `score`, `verdict`, `path`).

- [ ] **Step 1: Написать падающий тест**

Добавить в `tests/test_audio_qa_node.py`:

```python
import pytest
from backend.agents.content.factory import media_nodes
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.schemas import (
    HeroProfile, Line, Scene, VideoBrief, ASSISTANT_ROLE,
)


def _brief_two_line_scene():
    client = HeroProfile(name="Аня", appearance="x" * 30, role="клиент", voice_id="Sarah")
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0, cast_in_scene=["клиент"],
               lines=[Line(role=ASSISTANT_ROLE, text="Записал вас", on_screen=False),
                      Line(role="клиент", text="Спасибо большое", on_screen=True)])
    return VideoBrief(niche="auto", topic="t", hero=client, world="w",
                      style_preset="cinematic", cast=[client], scenes=[sc])


@pytest.mark.asyncio
async def test_audio_qa_per_line_one_reject_retries_scene_once():
    # реплика 0 бракована (пустой транскрипт), реплика 1 ок → сцена в retry, budget -1
    def _judge(path, expected, *, threshold):
        if "0" in path:  # voice_0_0.mp3 — брак
            return {"score": 0.1, "verdict": "reject", "transcript": "шум"}
        return {"score": 0.95, "verdict": "ok", "transcript": expected}

    state = {
        "brief": _brief_two_line_scene(), "errors": [],
        "scene_voices": [{"index": 0, "lines": [
            {"role": ASSISTANT_ROLE, "on_screen": False, "path": "voice_0_0.mp3"},
            {"role": "клиент", "on_screen": True, "path": "voice_0_1.mp3"},
        ]}],
        "audio_scores": [], "audio_scene_attempts": {},
        "audio_qa_budget": cfg.AUDIO_QA_RETRY_BUDGET,
    }
    out = await media_nodes.audio_qa_node(state, judge=_judge)
    assert out["audio_retry_indices"] == [0]                 # сцена, не реплика
    assert out["audio_qa_budget"] == cfg.AUDIO_QA_RETRY_BUDGET - 1  # один раз на сцену
    # scores несёт обе реплики
    idxs = {(s["index"], s["line_idx"]) for s in out["audio_scores"]}
    assert (0, 0) in idxs and (0, 1) in idxs
```

- [ ] **Step 2: Запустить — убедиться, что падает**

Run: `pytest tests/test_audio_qa_node.py -k per_line -v`
Expected: FAIL — узел читает `sc.dialogue` и старую форму scene_voices.

- [ ] **Step 3: Переписать тело audio_qa_node**

Заменить цикл в `audio_qa_node` (`media_nodes.py:515-535`). Ключ: перебор по репликам,
budget/attempts инкрементируются один раз на сцену (флаг `scene_flagged`):

```python
    for sc in brief.scenes:
        sv = voices.get(sc.index)
        if not sv:
            continue
        line_paths = sv.get("lines", [])
        attempt = attempts.get(sc.index, 0)
        scene_flagged = False
        for li, ln in enumerate(sc.lines):
            rec = line_paths[li] if li < len(line_paths) else None
            if not (rec and rec.get("path")):
                continue  # TTS упал ранее — нечего проверять
            verdict = judge(rec["path"], ln.text, threshold=cfg.AUDIO_QA_THRESHOLD)
            scores.append({"index": sc.index, "line_idx": li, "take": attempt,
                           "score": verdict["score"], "verdict": verdict["verdict"],
                           "transcript": verdict["transcript"],
                           "expected": ln.text, "path": rec["path"]})
            if verdict["verdict"] == "reject" and not scene_flagged:
                can_retry = budget > 0 and attempt + 1 < cfg.AUDIO_QA_MAX_ATTEMPTS_PER_SCENE
                if can_retry:
                    reject_pending.append(sc.index)
                    attempts[sc.index] = attempt + 1
                    budget -= 1
                    scene_flagged = True
                else:
                    errors.append(
                        f"audio_qa[{sc.index}.{li}]: озвучка принята после {attempt+1} "
                        f"попыток (score={verdict['score']:.2f} < порог {cfg.AUDIO_QA_THRESHOLD})")
                    scene_flagged = True
```

Удалить старую строку `if not sc.dialogue: continue` и обращение к `sc.dialogue`.
Обновить docstring узла (упомянуть per-line сверку).

- [ ] **Step 4: Запустить — убедиться, что зелёно**

Run: `pytest tests/test_audio_qa_node.py -v`
Expected: PASS.

- [ ] **Step 5: Коммит**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_audio_qa_node.py
git commit -m "feat(factory): audio_qa_node сверяет per-line, retry по индексу сцены"
```

---

### Task 9: E2E-регресс всей фабрики

**Files:**
- Test: весь `tests/` (регресс)

**Interfaces:**
- Consumes: все предыдущие задачи.

- [ ] **Step 1: Прогнать полный набор тестов фабрики**

Run: `pytest tests/ -k "factory or b2a or b2b or audio_qa or director or schema or valid" -v`
Expected: PASS. При падении регресса — чинить конкретный тест под новую модель `lines`,
НЕ ослабляя проверок (обновить фикстуры `dialogue`→`lines`, форму scene_voices).

- [ ] **Step 2: Грепнуть остатки sc.dialogue**

Run: `grep -rn "\.dialogue" backend/agents/content/factory/ --include=*.py`
Expected: пусто (все чтения переведены на `lines`). Если что-то осталось — перевести.

- [ ] **Step 3: Финальный коммит регресса (если были правки)**

```bash
git add -A
git commit -m "test(factory): регресс multi-line — фикстуры под lines, грепом убраны остатки dialogue"
```

---

## Self-Review

**Spec coverage:** модель Line+миграция (T1), валидатор (T2), режиссёр (T3), ASSISTANT_VOICE_ID (T4), озвучка per-line (T5), липсинк по on_screen + voice-over ветка (T6), overlay+freeze-tail (T7), аудио-QA per-line (T8), e2e-регресс (T9). Все разделы спеки покрыты.

**Открытый пункт для реализации (freeze-tail):** Task 7 накладывает voice-over с `duration=longest` (голос не обрезается по хвосту). Полный freeze-tail видео под длину голоса (`tpad` на нехватку) и смешанный тайминг «закадр→Avatar» (freeze_before) — реализуются в Task 7 при столкновении с реальной длительностью; если базовый `duration=longest`-overlay проходит e2e-smoke без визуального обрыва, freeze_before выносится в бэклог отдельной задачей (зафиксировать в докладе). Это осознанное упрощение, НЕ пропуск.

**Placeholder scan:** код приведён в каждом шаге; плейсхолдеров нет.

**Type consistency:** `scene_voices` форма `[{index, lines:[{role,on_screen,path}]}]` единообразна в T5/T6/T7/T8. `_on_screen_line`, `_voiceover_events`, `build_voiceover_mix_cmd`, `ASSISTANT_ROLE`, `ASSISTANT_VOICE_ID` — имена согласованы между задачами.
