# Сценарист — универсальный агент-драматург: план реализации

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Добавить в контент-фабрику универсального агента-Сценариста, который по любой теме в выбранном режиме пишет 3 варианта сценария (боль→сюжет→реплики), с human-gate выбора+ручной правки, интеграцией в Режиссёра, e2e-сборкой music_clip и сквозным выбором ориентации 9:16/16:9/1:1.

**Architecture:** Новый граф `screenwriter_graph` (3 узла, паттерн planner_graph) перед Режиссёром. Реестр режимов как данные. Новая таблица `content_scripts` — мост Сценарист→человек→Режиссёр. Тонкий API-роутер `/screenwriter` оркеструет выбор/правку/лирику/запуск; Streamlit-страница рендерит. Режиссёр получает опциональный `script` (обратная совместимость через `script=None`). Монтажёр берёт размер кадра из `norm_target(aspect_ratio)`.

**Tech Stack:** Python 3.11, LangGraph, FastAPI, SQLAlchemy 2.0 (`Mapped[...]`), Alembic, Pydantic v2, pytest, ffmpeg, Streamlit. LLM через `backend.core.llm_router` (`acomplete`). Медиа через KIE (Suno/Kling/Veo/Seedance) — клиенты уже есть.

## Global Constraints

- Type hinting обязателен; docstrings Google Style (правило CLAUDE.md).
- Никаких API-ключей в коде — только `os.environ`/settings.
- LLM-вызовы: `router.acomplete(prompt=..., system_prompt=..., task_type="content", raise_on_exhausted=True)`. Для полного JSON ставить `max_tokens=4000` (урок B1: 1000 обрывает).
- Зависимости узлов графа инъектируются через `functools.partial` (`router=`, `session_factory=`) — для подмены в тестах.
- После `session.commit()` объект detached — НЕ обращаться к `row.id` вне сессии, логировать локальную переменную (урок B2b DetachedInstanceError).
- Валидаторы возвращают `list[str]` (человекочитаемые ошибки) для retry-фидбэка LLM — паттерн `validate_brief`.
- Файлы миграций: `alembic/versions/YYYYMMDD_HHMM_name.py`, `down_revision` = предыдущая ревизия (последняя: `20260706_1200`).
- Ветка работы: `fix/b1-director-e2e` (главное дерево). Параллельные агенты — свои worktree.
- Все команды pytest запускать с backend на порту 8001 не нужно (юнит-тесты БД мокают session_factory).

---

## File Structure

**Создаём:**
- `backend/agents/content/factory/mode_registry.py` — реестр режимов `ScriptMode` (данные + сборка формулы для промпта).
- `backend/agents/content/factory/script_schemas.py` — Pydantic-схемы `Beat`, `MusicBrief`, `Script`.
- `backend/agents/content/factory/script_validation.py` — `validate_script`.
- `backend/agents/content/factory/screenwriter_prompts.py` — system + builder промптов Сценариста.
- `backend/agents/content/factory/screenwriter_state.py` — `ScreenwriterState` (TypedDict).
- `backend/agents/content/factory/screenwriter_nodes.py` — узлы графа.
- `backend/agents/content/factory/screenwriter_graph.py` — `_build_graph` + `run()`.
- `backend/agents/content/factory/script_repo.py` — персистентность `content_scripts`.
- `backend/api/screenwriter.py` — API-роутер.
- `alembic/versions/20260708_1200_content_scripts.py` — миграция таблицы.
- Тесты: `tests/test_screenwriter_registry.py`, `tests/test_screenwriter_scripts.py`, `tests/test_screenwriter_validation.py`, `tests/test_screenwriter_graph.py`, `tests/test_script_repo.py`, `tests/test_screenwriter_api.py`, `tests/test_director_with_script.py`, `tests/test_music_clip_lipsync.py`, `tests/test_aspect_ratio.py`.

**Модифицируем:**
- `backend/db/models.py` — модель `ContentScript`.
- `backend/agents/content/factory/director_prompts.py` — `build_director_prompt` принимает `script`.
- `backend/agents/content/factory/production_nodes.py` — `direct_storyboard_node` принимает `script`.
- `backend/agents/content/factory/production_graph.py` — `run(..., script=None)`.
- `backend/agents/content/factory/production_state.py` — поле `script` + `aspect_ratio`.
- `backend/agents/content/factory/assembler.py` — `norm_target(aspect_ratio)` вместо константы.
- `backend/agents/content/factory/media_state.py`, `media_nodes.py` — проброс `aspect_ratio`, липсинк music_clip.
- `backend/main.py` — регистрация `screenwriter_router`.
- админ Streamlit-страница (путь уточнить в Фазе E при разведке UI).

---

## ФАЗА A — Ядро Сценариста

### Task A1: Реестр режимов

**Files:**
- Create: `backend/agents/content/factory/mode_registry.py`
- Test: `tests/test_screenwriter_registry.py`

**Interfaces:**
- Produces: `MODES: dict[str, ScriptMode]`; `ScriptMode` (dataclass) с полями `name: str`, `formula: str`, `pain_source: str` (`"icp"|"brief"|"none"`), `default_aspect: str`, `has_dialogue: bool`, `default_duration_sec: float`; `get_mode(name: str) -> ScriptMode` (KeyError-обёртка → ValueError со списком валидных).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_registry.py
import pytest
from backend.agents.content.factory.mode_registry import MODES, get_mode, ScriptMode


def test_all_six_modes_present():
    assert set(MODES) == {
        "sales_reels", "ad_custom", "music_clip", "promo", "cartoon", "short_film"
    }


def test_sales_reels_uses_icp_pain():
    m = get_mode("sales_reels")
    assert m.pain_source == "icp"
    assert m.default_aspect == "9:16"
    assert m.has_dialogue is True


def test_music_clip_no_dialogue_no_pain():
    m = get_mode("music_clip")
    assert m.pain_source == "none"
    assert m.has_dialogue is False


def test_get_mode_unknown_raises_valueerror_listing_valid():
    with pytest.raises(ValueError) as e:
        get_mode("tiktok_dance")
    assert "sales_reels" in str(e.value)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_screenwriter_registry.py -v`
Expected: FAIL с `ModuleNotFoundError: mode_registry`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/mode_registry.py
"""Реестр режимов Сценариста: формат = данные, не хардкод логики.

Каждый режим несёт свою драматургическую формулу (для промпта), источник боли/
оффера и дефолты. Добавить режим = добавить запись в MODES.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScriptMode:
    """Один режим сценария.

    Attributes:
        name: идентификатор режима.
        formula: драматургическая формула — вставляется в промпт Сценариста.
        pain_source: откуда берётся боль/оффер ("icp" | "brief" | "none").
        default_aspect: дефолтная ориентация ("9:16" | "16:9" | "1:1").
        has_dialogue: есть ли речь героев (False — клип/инструментал).
        default_duration_sec: ориентир длины ролика.
    """

    name: str
    formula: str
    pain_source: str
    default_aspect: str
    has_dialogue: bool
    default_duration_sec: float


MODES: dict[str, ScriptMode] = {
    "sales_reels": ScriptMode(
        "sales_reels",
        "Формула Pain-Mapper: покажи боль владельца бизнеса → как AI-агент её "
        "снимает → выгода. Завязка(боль)→поворот(агент)→развязка(выгода).",
        "icp", "9:16", True, 20.0,
    ),
    "ad_custom": ScriptMode(
        "ad_custom",
        "Реклама продукта заказчика: боль клиента заказчика → оффер продукта → CTA.",
        "brief", "9:16", True, 20.0,
    ),
    "music_clip": ScriptMode(
        "music_clip",
        "Образный видеоряд под музыкальный трек: настроение и ритм ведут. "
        "Биты — визуальные образы под структуру песни (куплет/припев).",
        "none", "9:16", False, 30.0,
    ),
    "promo": ScriptMode(
        "promo",
        "Промо: продукт → его ценность → призыв к действию.",
        "brief", "9:16", True, 25.0,
    ),
    "cartoon": ScriptMode(
        "cartoon",
        "Мультфильм: сюжет с завязкой, развитием и развязкой; арка персонажа.",
        "none", "16:9", True, 45.0,
    ),
    "short_film": ScriptMode(
        "short_film",
        "Короткометражка: многосценный нарратив, арки персонажей, кульминация.",
        "none", "16:9", True, 120.0,
    ),
}


def get_mode(name: str) -> ScriptMode:
    """Возвращает режим по имени.

    Args:
        name: идентификатор режима.

    Returns:
        Запись ScriptMode.

    Raises:
        ValueError: если режим неизвестен (в сообщении — список валидных).
    """
    try:
        return MODES[name]
    except KeyError:
        raise ValueError(
            f"неизвестный режим {name!r}; валидные: {', '.join(sorted(MODES))}"
        )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_screenwriter_registry.py -v`
Expected: PASS (4 теста).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/mode_registry.py tests/test_screenwriter_registry.py
git commit -m "feat(screenwriter): реестр режимов ScriptMode (данные, не хардкод)"
```

---

### Task A2: Схемы Script / Beat / MusicBrief

**Files:**
- Create: `backend/agents/content/factory/script_schemas.py`
- Test: `tests/test_screenwriter_scripts.py` (часть про схемы)

**Interfaces:**
- Produces: `Beat(index, purpose, action, who=[], line=None, sung_on_screen=False)`; `MusicBrief(suno_prompt, lyrics=None, structure)`; `Script(mode, topic, logline, tone, beats, message, pain=None, music_brief=None, target_duration_sec=None, aspect_ratio="9:16")`. Все Pydantic v2 `BaseModel`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_scripts.py
from backend.agents.content.factory.script_schemas import Beat, MusicBrief, Script


def test_beat_defaults():
    b = Beat(index=0, purpose="завязка", action="владелец тонет в заявках")
    assert b.who == []
    assert b.line is None
    assert b.sung_on_screen is False


def test_script_minimal_sales_reels():
    s = Script(
        mode="sales_reels", topic="напоминания клиентам",
        logline="AI освобождает мастера от рутины напоминаний",
        tone="тепло", message="освободи время — доверь рутину агенту",
        beats=[Beat(index=0, purpose="завязка", action="хаос заявок",
                    line="Опять забыл перезвонить...")],
        pain="теряет клиентов из-за забытых напоминаний",
    )
    assert s.aspect_ratio == "9:16"
    assert s.music_brief is None


def test_script_music_clip_with_brief():
    s = Script(
        mode="music_clip", topic="летний вайб", logline="город просыпается",
        tone="драйв", message="лови момент",
        beats=[Beat(index=0, purpose="припев", action="девушка поёт на крыше",
                    line="Солнце над городом", sung_on_screen=True)],
        music_brief=MusicBrief(suno_prompt="upbeat summer pop", lyrics="Солнце над городом",
                               structure="куплет-припев"),
        aspect_ratio="16:9",
    )
    assert s.music_brief.suno_prompt == "upbeat summer pop"
    assert s.beats[0].sung_on_screen is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_screenwriter_scripts.py -v`
Expected: FAIL с `ModuleNotFoundError: script_schemas`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/script_schemas.py
"""Схемы сценария — контракт Сценариста. Форматно-нейтральное ядро + под-брифы.

Script — товар Сценариста (любой режим). Beat крупнее кадра: Режиссёр раскладывает
бит в 1+ сцен. music_brief/pain — опциональные под-брифы конкретных режимов.
См. спеку 2026-07-08-screenwriter-agent-design.md.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class Beat(BaseModel):
    """Один сюжетный бит (НЕ кадр).

    Attributes:
        index: порядковый номер бита (с 0).
        purpose: роль в драматургии ("завязка"|"поворот"|"развязка"|"припев"...).
        action: что происходит в бите.
        who: кто в кадре (роли; пусто — без героев).
        line: реплика одной строкой; для music_clip — фрагмент лирики сцены
            (None — без речи/вокала в кадре).
        sung_on_screen: music_clip — персонаж поёт в кадре (→ липсинк-сцена).
    """

    index: int
    purpose: str
    action: str
    who: list[str] = Field(default_factory=list)
    line: str | None = None
    sung_on_screen: bool = False


class MusicBrief(BaseModel):
    """Бриф трека для Suno (music_clip).

    Attributes:
        suno_prompt: промпт стиля/жанра для Suno.
        lyrics: черновая лирика (None — инструментал).
        structure: желаемая структура ("куплет-припев-куплет").
    """

    suno_prompt: str
    lyrics: str | None = None
    structure: str


class Script(BaseModel):
    """Сценарий ролика — товар Сценариста. Форматно-нейтральное ядро.

    Attributes:
        mode: режим из реестра.
        topic: тема/бриф (любая).
        logline: одна фраза о чём это.
        tone: настроение/тон.
        beats: сюжетные биты (3-N).
        message: финальный посыл/CTA-мысль.
        pain: sales_reels/ad_custom — боль (ICP или бриф заказчика).
        music_brief: music_clip — бриф трека.
        target_duration_sec: ориентир длины.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
    """

    mode: str
    topic: str
    logline: str
    tone: str
    beats: list[Beat] = Field(default_factory=list)
    message: str
    pain: str | None = None
    music_brief: MusicBrief | None = None
    target_duration_sec: float | None = None
    aspect_ratio: str = "9:16"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_screenwriter_scripts.py -v`
Expected: PASS (3 теста).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/script_schemas.py tests/test_screenwriter_scripts.py
git commit -m "feat(screenwriter): схемы Script/Beat/MusicBrief"
```

---

### Task A3: Валидатор `validate_script`

**Files:**
- Create: `backend/agents/content/factory/script_validation.py`
- Test: `tests/test_screenwriter_validation.py`

**Interfaces:**
- Consumes: `Script`, `Beat`, `MusicBrief` из A2; `get_mode` из A1.
- Produces: `validate_script(script: Script) -> list[str]` (пустой список = валиден).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_validation.py
from backend.agents.content.factory.script_schemas import Beat, MusicBrief, Script
from backend.agents.content.factory.script_validation import validate_script


def _beats(n):
    return [Beat(index=i, purpose="p", action="a") for i in range(n)]


def test_valid_sales_reels_passes():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3), pain="боль есть")
    assert validate_script(s) == []


def test_too_few_beats_fails():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(2), pain="боль")
    assert any("бит" in e for e in validate_script(s))


def test_bad_indices_fail():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w", message="m",
               pain="боль",
               beats=[Beat(index=0, purpose="p", action="a"),
                      Beat(index=5, purpose="p", action="a"),
                      Beat(index=2, purpose="p", action="a")])
    assert any("index" in e for e in validate_script(s))


def test_sales_reels_without_pain_fails():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("pain" in e or "боль" in e for e in validate_script(s))


def test_music_clip_without_music_brief_fails():
    s = Script(mode="music_clip", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("music_brief" in e for e in validate_script(s))


def test_music_clip_singing_beat_without_line_fails():
    s = Script(mode="music_clip", topic="t", logline="l", tone="w", message="m",
               music_brief=MusicBrief(suno_prompt="pop", structure="куплет"),
               beats=[Beat(index=0, purpose="p", action="a"),
                      Beat(index=1, purpose="p", action="a"),
                      Beat(index=2, purpose="p", action="поёт", sung_on_screen=True)])
    assert any("line" in e or "лирик" in e for e in validate_script(s))


def test_unknown_mode_fails():
    s = Script(mode="tiktok", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("режим" in e for e in validate_script(s))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_screenwriter_validation.py -v`
Expected: FAIL с `ModuleNotFoundError: script_validation`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/script_validation.py
"""Детерминированный валидатор Script (инвариант перед дорогой генерацией).

LLM решает ЧТО написать, backend проверяет корректность до передачи Режиссёру.
Ошибки — списком строк для retry-фидбэка (паттерн validate_brief).
"""
from __future__ import annotations

from backend.agents.content.factory.mode_registry import MODES
from backend.agents.content.factory.script_schemas import Script

MIN_BEATS = 3


def validate_script(script: Script) -> list[str]:
    """Проверяет сценарий по правилам режима.

    Args:
        script: сценарий от Сценариста.

    Returns:
        Список человекочитаемых ошибок; пустой = валиден.
    """
    errors: list[str] = []

    mode = MODES.get(script.mode)
    if mode is None:
        errors.append(f"неизвестный режим {script.mode!r}")
        return errors  # без режима остальные правила бессмысленны

    if len(script.beats) < MIN_BEATS:
        errors.append(f"нужно ≥{MIN_BEATS} бит, получено {len(script.beats)}")

    for pos, b in enumerate(script.beats):
        if b.index != pos:
            errors.append(f"index бита должен идти подряд с 0: позиция {pos} → index={b.index}")

    if mode.pain_source in ("icp", "brief") and not (script.pain or "").strip():
        errors.append(f"режим {script.mode}: поле pain (боль) обязательно, пусто")

    if script.mode == "music_clip":
        if script.music_brief is None:
            errors.append("music_clip: music_brief обязателен")
        for pos, b in enumerate(script.beats):
            if b.sung_on_screen and not (b.line or "").strip():
                errors.append(f"бит {pos}: sung_on_screen=True, но line (лирика) пуст")

    return errors
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_screenwriter_validation.py -v`
Expected: PASS (7 тестов).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/script_validation.py tests/test_screenwriter_validation.py
git commit -m "feat(screenwriter): validate_script с правилами режимов"
```

---

### Task A4: Промпты Сценариста

**Files:**
- Create: `backend/agents/content/factory/screenwriter_prompts.py`
- Test: `tests/test_screenwriter_scripts.py` (добавить блок про промпты)

**Interfaces:**
- Consumes: `get_mode` из A1.
- Produces: `SCREENWRITER_SYSTEM_PROMPT: str`; `build_screenwriter_prompt(mode: str, topic: str, aspect_ratio: str, icp_pain: str | None = None) -> str`; `build_script_retry_feedback(errors: list[str]) -> str`. Промпт требует ВЕРНУТЬ JSON-массив из 3 объектов Script.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_scripts.py  (добавить)
from backend.agents.content.factory.screenwriter_prompts import (
    build_screenwriter_prompt, build_script_retry_feedback, SCREENWRITER_SYSTEM_PROMPT,
)


def test_prompt_includes_mode_formula_and_topic():
    p = build_screenwriter_prompt("sales_reels", "напоминания", "9:16")
    assert "Pain-Mapper" in p
    assert "напоминания" in p
    assert "9:16" in p


def test_prompt_injects_icp_pain_for_sales_reels():
    p = build_screenwriter_prompt("sales_reels", "тема", "9:16",
                                  icp_pain="теряет заявки из-за медленных ответов")
    assert "теряет заявки" in p


def test_system_prompt_demands_three_variants_json():
    assert "3" in SCREENWRITER_SYSTEM_PROMPT
    assert "JSON" in SCREENWRITER_SYSTEM_PROMPT


def test_retry_feedback_lists_errors():
    fb = build_script_retry_feedback(["нужно ≥3 бит", "pain пуст"])
    assert "нужно ≥3 бит" in fb and "pain пуст" in fb
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_screenwriter_scripts.py -k prompt -v`
Expected: FAIL с `ModuleNotFoundError: screenwriter_prompts`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/screenwriter_prompts.py
"""Промпты Сценариста: генерация 3 вариантов Script + retry-фидбэк валидатора."""
from __future__ import annotations

from backend.agents.content.factory.mode_registry import get_mode

SCREENWRITER_SYSTEM_PROMPT = (
    "Ты сценарист-драматург коротких видео. Пишешь сценарий по заданной теме и "
    "режиму. Верни СТРОГО JSON-МАССИВ из 3 РАЗНЫХ вариантов сценария (разные углы "
    "подачи одной темы).\n"
    "Каждый объект-Script со ВСЕМИ полями:\n"
    "- mode (строка): режим (дан во вводе, скопируй дословно);\n"
    "- topic (строка): тема (дана во вводе);\n"
    "- logline (строка): одна фраза, о чём ролик;\n"
    "- tone (строка): настроение/тон;\n"
    "- beats: массив из 3+ битов; бит — объект {index (с 0, по порядку), "
    "purpose (роль: завязка/поворот/развязка/припев), action (что происходит), "
    "who (массив ролей в кадре, [] если нет), line (реплика ОДНОЙ строкой ИЛИ null; "
    "для музыкального клипа — фрагмент лирики сцены), sung_on_screen (bool: персонаж "
    "поёт в кадре — только для клипа)};\n"
    "- message (строка): финальный посыл;\n"
    "- pain (строка ИЛИ null): боль (заполни для продающих/рекламных режимов);\n"
    "- music_brief (объект ИЛИ null): для музыкального клипа "
    "{suno_prompt (стиль/жанр трека), lyrics (текст песни ИЛИ null), structure};\n"
    "- aspect_ratio (строка): ориентация (дана во вводе, скопируй);\n"
    "- target_duration_sec (число ИЛИ null).\n"
    "Верни ТОЛЬКО JSON-массив из 3 объектов, без пояснений."
)


def build_screenwriter_prompt(
    mode: str, topic: str, aspect_ratio: str, icp_pain: str | None = None,
) -> str:
    """Собирает user-промпт Сценариста.

    Args:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
        icp_pain: боль ниши из ICP (для sales_reels; None — если не задана).

    Returns:
        User-промпт для acomplete.
    """
    m = get_mode(mode)
    pain_block = (
        f"\nБоль ниши (используй как основу pain): {icp_pain}"
        if icp_pain and m.pain_source == "icp"
        else ""
    )
    return (
        f"Режим: {mode}.\n"
        f"Драматургическая формула режима: {m.formula}\n"
        f"Тема/бриф: {topic}.\n"
        f"Ориентация кадра: {aspect_ratio}.\n"
        f"Ориентир длины: ~{m.default_duration_sec:.0f} сек.{pain_block}\n"
        f"Напиши 3 разных варианта сценария по формуле режима. Каждый — свой угол подачи."
    )


def build_script_retry_feedback(errors: list[str]) -> str:
    """Фидбэк для повторной генерации после провала валидации.

    Args:
        errors: ошибки от validate_script.

    Returns:
        Текст с перечнем ошибок и инструкцией исправить.
    """
    bullets = "\n".join(f"- {e}" for e in errors)
    return (
        f"Прошлый ответ не прошёл проверку. Ошибки:\n{bullets}\n"
        f"Исправь и верни корректный JSON-массив из 3 Script."
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_screenwriter_scripts.py -k prompt -v`
Expected: PASS (4 теста).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/screenwriter_prompts.py tests/test_screenwriter_scripts.py
git commit -m "feat(screenwriter): промпты — 3 варианта Script + retry-фидбэк"
```

---

### Task A5: Стейт и узлы графа Сценариста

**Files:**
- Create: `backend/agents/content/factory/screenwriter_state.py`
- Create: `backend/agents/content/factory/screenwriter_nodes.py`
- Test: `tests/test_screenwriter_graph.py` (узлы)

**Interfaces:**
- Consumes: `Script`/A2, `validate_script`/A3, промпты/A4, `get_mode`/A1, `router.acomplete`.
- Produces: `ScreenwriterState` (TypedDict: `mode, topic, aspect_ratio, icp_pain, scripts: list[Script], errors, variant_group`); `write_scripts_node(state, *, router) -> dict`; `_strip_json(raw) -> str` (переиспользуем паттерн из production_nodes — скопировать локально, не импортировать между агентами).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_screenwriter_graph.py
import json
import pytest
from backend.agents.content.factory.screenwriter_nodes import write_scripts_node
from backend.agents.content.factory.script_schemas import Script


class _FakeRouter:
    def __init__(self, replies):
        self._replies = list(replies)
        self.calls = 0

    async def acomplete(self, **kw):
        self.calls += 1
        return self._replies.pop(0)


def _valid_three():
    one = {"mode": "sales_reels", "topic": "t", "logline": "l", "tone": "w",
           "message": "m", "pain": "боль",
           "beats": [{"index": i, "purpose": "p", "action": "a"} for i in range(3)],
           "aspect_ratio": "9:16"}
    return json.dumps([one, one, one])


@pytest.mark.asyncio
async def test_write_scripts_returns_three_valid():
    r = _FakeRouter([_valid_three()])
    state = {"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16",
             "icp_pain": None, "scripts": [], "errors": [], "variant_group": ""}
    out = await write_scripts_node(state, router=r)
    assert len(out["scripts"]) == 3
    assert all(isinstance(s, Script) for s in out["scripts"])


@pytest.mark.asyncio
async def test_write_scripts_retries_then_succeeds():
    bad = json.dumps([{"mode": "sales_reels", "topic": "t", "logline": "l",
                       "tone": "w", "message": "m", "beats": []}] * 3)  # 0 бит, нет pain
    r = _FakeRouter([bad, _valid_three()])
    state = {"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16",
             "icp_pain": None, "scripts": [], "errors": [], "variant_group": ""}
    out = await write_scripts_node(state, router=r)
    assert r.calls == 2
    assert len(out["scripts"]) == 3


@pytest.mark.asyncio
async def test_write_scripts_fatal_after_retries():
    bad = json.dumps([{"mode": "x", "topic": "t", "logline": "l", "tone": "w",
                       "message": "m", "beats": []}] * 3)
    r = _FakeRouter([bad, bad, bad])
    state = {"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16",
             "icp_pain": None, "scripts": [], "errors": [], "variant_group": ""}
    with pytest.raises(ValueError):
        await write_scripts_node(state, router=r)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_screenwriter_graph.py -v`
Expected: FAIL с `ModuleNotFoundError: screenwriter_nodes`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/screenwriter_state.py
"""Состояние графа Сценариста."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.script_schemas import Script


class ScreenwriterState(TypedDict):
    """Состояние графа Сценариста.

    Attributes:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация "9:16"|"16:9"|"1:1".
        icp_pain: боль ниши из ICP (sales_reels) или None.
        scripts: 3 сгенерированных сценария.
        errors: накопленные ошибки/деградации.
        variant_group: UUID группы вариантов (проставляется на персисте).
    """

    mode: str
    topic: str
    aspect_ratio: str
    icp_pain: str | None
    scripts: list[Script]
    errors: list[str]
    variant_group: str
```

```python
# backend/agents/content/factory/screenwriter_nodes.py
"""Узлы графа Сценариста: write_scripts (валидация-retry ×3) → persist.

Режиссёр-паттерн: фатал после MAX_RETRIES (сценарий — ядро). _strip_json —
локальная копия (агенты не импортируют друг у друга утилиты).
"""
from __future__ import annotations

import json

from loguru import logger

from backend.agents.content.factory.screenwriter_prompts import (
    SCREENWRITER_SYSTEM_PROMPT, build_screenwriter_prompt, build_script_retry_feedback,
)
from backend.agents.content.factory.screenwriter_state import ScreenwriterState
from backend.agents.content.factory.script_schemas import Script
from backend.agents.content.factory.script_validation import validate_script

MAX_SCRIPT_RETRIES = 3


def _strip_json(raw: str) -> str:
    """Убирает markdown-обёртку ```json ... ``` из ответа LLM.

    Args:
        raw: сырой ответ LLM.

    Returns:
        Строка, готовая к json.loads.
    """
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1] if "```" in raw[3:] else raw[3:]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip("` \n")


def _parse_three(raw: str) -> list[Script]:
    """Парсит JSON-массив из 3 Script.

    Args:
        raw: сырой JSON-ответ.

    Returns:
        Список из 3 Script.

    Raises:
        Exception: невалидный JSON/схема — повод для retry.
    """
    data = json.loads(_strip_json(raw))
    return [Script(**item) for item in data]


async def write_scripts_node(state: ScreenwriterState, *, router) -> dict:
    """Генерит 3 варианта Script с валидацией-retry (до 3 попыток).

    Args:
        state: стейт графа (mode, topic, aspect_ratio, icp_pain).
        router: LLM-роутер с acomplete.

    Returns:
        dict с ключом ``scripts`` (список из 3 Script).

    Raises:
        ValueError: если за MAX_SCRIPT_RETRIES не получено 3 валидных Script.
    """
    base = build_screenwriter_prompt(
        state["mode"], state["topic"], state["aspect_ratio"], state["icp_pain"],
    )
    last_errors: list[str] = []
    for attempt in range(1, MAX_SCRIPT_RETRIES + 1):
        prompt = base if not last_errors else base + "\n\n" + build_script_retry_feedback(last_errors)
        raw = await router.acomplete(
            prompt=prompt, system_prompt=SCREENWRITER_SYSTEM_PROMPT,
            task_type="content", raise_on_exhausted=True, max_tokens=4000,
        )
        try:
            scripts = _parse_three(raw)
        except Exception as e:  # noqa: BLE001 — невалидный JSON = ещё попытка
            last_errors = [f"невалидный JSON-массив Script: {e}"]
            logger.warning("screenwriter attempt {} parse failed: {}", attempt, e)
            continue
        if len(scripts) != 3:
            last_errors = [f"ожидалось 3 варианта, получено {len(scripts)}"]
            continue
        all_errors: list[str] = []
        for i, s in enumerate(scripts):
            all_errors += [f"вариант {i}: {e}" for e in validate_script(s)]
        if not all_errors:
            logger.info("screenwriter ok on attempt {}", attempt)
            return {"scripts": scripts}
        last_errors = all_errors
        logger.warning("screenwriter attempt {} invalid: {}", attempt, all_errors)
    raise ValueError(
        f"Сценарист не выдал 3 валидных Script за {MAX_SCRIPT_RETRIES} попыток: {last_errors}"
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_screenwriter_graph.py -v`
Expected: PASS (3 теста).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/screenwriter_state.py backend/agents/content/factory/screenwriter_nodes.py tests/test_screenwriter_graph.py
git commit -m "feat(screenwriter): write_scripts_node с валидацией-retry ×3"
```

---

## ФАЗА B — Персистентность и human-gate

### Task B1: Модель ContentScript + миграция

**Files:**
- Modify: `backend/db/models.py` (добавить класс `ContentScript` в конец)
- Create: `alembic/versions/20260708_1200_content_scripts.py`
- Test: `tests/test_script_repo.py` (импорт-проверка модели)

**Interfaces:**
- Produces: `ContentScript` (SQLAlchemy) с полями `id, created_at, mode, topic, script (JSONB), script_edited (JSONB|null), status, variant_group (UUID), lyrics_final (Text|null), track_url (Text|null), storyboard_id (UUID|null)`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_script_repo.py
def test_content_script_model_columns():
    from backend.db.models import ContentScript
    cols = set(ContentScript.__table__.columns.keys())
    assert {"id", "mode", "topic", "script", "script_edited", "status",
            "variant_group", "lyrics_final", "track_url", "storyboard_id"} <= cols
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_script_repo.py::test_content_script_model_columns -v`
Expected: FAIL с `ImportError: cannot import name 'ContentScript'`.

- [ ] **Step 3: Write minimal implementation**

В конец `backend/db/models.py` (после класса `Storyboard`) добавить:

```python
class ContentScript(Base):
    """Мост Сценарист → человек → Режиссёр: варианты сценария с human-gate."""

    __tablename__ = "content_scripts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    mode: Mapped[str] = mapped_column(String(32), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    script: Mapped[dict] = mapped_column(JSONB, nullable=False)
    script_edited: Mapped[dict | None] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")
    variant_group: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    lyrics_final: Mapped[str | None] = mapped_column(Text)
    track_url: Mapped[str | None] = mapped_column(Text)
    storyboard_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
```

Создать миграцию:

```python
# alembic/versions/20260708_1200_content_scripts.py
"""content_scripts table (screenwriter human-gate)

Revision ID: 20260708_1200
Revises: 20260706_1200
Create Date: 2026-07-08

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260708_1200"
down_revision = "20260706_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_scripts",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("mode", sa.String(32), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("script", JSONB, nullable=False),
        sa.Column("script_edited", JSONB),
        sa.Column("status", sa.String(16), nullable=False, server_default="draft"),
        sa.Column("variant_group", UUID(as_uuid=True), nullable=False),
        sa.Column("lyrics_final", sa.Text),
        sa.Column("track_url", sa.Text),
        sa.Column("storyboard_id", UUID(as_uuid=True)),
    )
    op.create_index("ix_content_scripts_variant_group", "content_scripts",
                    ["variant_group"])


def downgrade() -> None:
    op.drop_index("ix_content_scripts_variant_group", "content_scripts")
    op.drop_table("content_scripts")
```

- [ ] **Step 4: Run test + проверить миграцию оффлайн**

Run: `python -m pytest tests/test_script_repo.py::test_content_script_model_columns -v`
Expected: PASS.
Run: `python -c "import alembic.config; alembic.config.main(['heads'])"` (или `alembic heads`) — Expected: одна голова `20260708_1200`.

- [ ] **Step 5: Commit**

```bash
git add backend/db/models.py alembic/versions/20260708_1200_content_scripts.py tests/test_script_repo.py
git commit -m "feat(screenwriter): модель ContentScript + миграция content_scripts"
```

---

### Task B2: Репозиторий — save 3 варианта + persist-узел + граф

**Files:**
- Create: `backend/agents/content/factory/script_repo.py`
- Modify: `backend/agents/content/factory/screenwriter_nodes.py` (добавить `persist_scripts_node`, `load_brief_node`)
- Create: `backend/agents/content/factory/screenwriter_graph.py`
- Test: `tests/test_script_repo.py`, `tests/test_screenwriter_graph.py` (граф e2e с фейками)

**Interfaces:**
- Consumes: `Script`/A2, `ScreenwriterState`/A5, `ContentScript`/B1.
- Produces: `save_scripts(*, session_factory, mode, topic, scripts) -> tuple[str, list[str]]` (возвращает `variant_group`, список `script_id`); `load_brief_node(state, *, ...) -> dict`; `persist_scripts_node(state, *, session_factory) -> dict`; `run(*, mode, topic, aspect_ratio, icp_pain=None, router=None, session_factory=None) -> dict`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_script_repo.py  (добавить)
import uuid
from backend.agents.content.factory.script_schemas import Beat, Script
from backend.agents.content.factory.script_repo import save_scripts


def _fake_session_factory():
    from unittest.mock import MagicMock
    from contextlib import contextmanager
    store = {"added": []}
    @contextmanager
    def factory():
        s = MagicMock()
        s.add.side_effect = lambda o: store["added"].append(o)
        yield s
    factory.store = store
    return factory


def _script(mode="sales_reels"):
    return Script(mode=mode, topic="t", logline="l", tone="w", message="m",
                  pain="боль", beats=[Beat(index=i, purpose="p", action="a") for i in range(3)])


def test_save_scripts_writes_three_with_shared_group():
    sf = _fake_session_factory()
    vg, ids = save_scripts(session_factory=sf, mode="sales_reels", topic="t",
                           scripts=[_script(), _script(), _script()])
    assert len(ids) == 3
    assert len(sf.store["added"]) == 3
    groups = {o.variant_group for o in sf.store["added"]}
    assert len(groups) == 1  # общий variant_group
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_script_repo.py -k save_scripts -v`
Expected: FAIL с `ModuleNotFoundError: script_repo`.

- [ ] **Step 3: Write minimal implementation**

```python
# backend/agents/content/factory/script_repo.py
"""Персистентность content_scripts: 3 варианта под общим variant_group.

status: draft → chosen/discarded → lyrics_ready → in_production → produced.
После commit объект detached — логируем локальные значения (урок B2b).
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.script_schemas import Script
from backend.db.models import ContentScript
from backend.db.session import get_session


def save_scripts(
    *, session_factory=get_session, mode: str, topic: str, scripts: list[Script],
) -> tuple[str, list[str]]:
    """Пишет 3 варианта (status=draft) под общим variant_group.

    Args:
        session_factory: фабрика сессии.
        mode: режим.
        topic: тема.
        scripts: список Script (обычно 3).

    Returns:
        (variant_group как str, список script_id как str).
    """
    vg = uuid.uuid4()
    ids: list[str] = []
    with session_factory() as s:
        for sc in scripts:
            row = ContentScript(
                mode=mode, topic=topic, script=sc.model_dump(),
                variant_group=vg, status="draft")
            row.id = uuid.uuid4()
            s.add(row)
            ids.append(str(row.id))
        s.commit()
    logger.info("scripts saved: group={} n={}", vg, len(ids))
    return str(vg), ids
```

Добавить в `screenwriter_nodes.py`:

```python
from backend.agents.content.factory.mode_registry import get_mode
from backend.agents.content.factory.script_repo import save_scripts


def load_brief_node(state: ScreenwriterState) -> dict:
    """Досыпает дефолты режима: если aspect_ratio пуст — берёт дефолт режима.

    Args:
        state: стейт (mode, topic, aspect_ratio, icp_pain).

    Returns:
        dict с нормализованным aspect_ratio.
    """
    m = get_mode(state["mode"])
    aspect = state["aspect_ratio"] or m.default_aspect
    return {"aspect_ratio": aspect}


def persist_scripts_node(state: ScreenwriterState, *, session_factory) -> dict:
    """Пишет 3 варианта в content_scripts, возвращает variant_group.

    Args:
        state: стейт (mode, topic, scripts).
        session_factory: фабрика сессии.

    Returns:
        dict с variant_group.
    """
    vg, _ids = save_scripts(
        session_factory=session_factory, mode=state["mode"],
        topic=state["topic"], scripts=state["scripts"])
    return {"variant_group": vg}
```

Создать граф:

```python
# backend/agents/content/factory/screenwriter_graph.py
"""Граф Сценариста: load_brief → write_scripts → persist_scripts.

Заканчивается на «3 черновика в БД». Выбор/правка/лирика/запуск Режиссёра —
оркестрация в API-слое, НЕ узлы графа.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import screenwriter_nodes as nodes
from backend.agents.content.factory.screenwriter_state import ScreenwriterState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф Сценариста из 3 узлов."""
    g = StateGraph(ScreenwriterState)
    g.add_node("load_brief", nodes.load_brief_node)
    g.add_node("write_scripts", partial(nodes.write_scripts_node, router=router))
    g.add_node("persist_scripts", partial(nodes.persist_scripts_node, session_factory=session_factory))
    g.set_entry_point("load_brief")
    g.add_edge("load_brief", "write_scripts")
    g.add_edge("write_scripts", "persist_scripts")
    g.add_edge("persist_scripts", END)
    return g.compile()


async def run(
    *, mode: str, topic: str, aspect_ratio: str = "", icp_pain: str | None = None,
    router=None, session_factory=None,
) -> dict:
    """Прогоняет граф Сценариста и возвращает финальный state.

    Args:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация ("" → дефолт режима).
        icp_pain: боль ниши из ICP (sales_reels) или None.
        router: LLM-роутер (None → дефолт).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный ScreenwriterState как dict (variant_group, scripts).
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: ScreenwriterState = {
        "mode": mode, "topic": topic, "aspect_ratio": aspect_ratio,
        "icp_pain": icp_pain, "scripts": [], "errors": [], "variant_group": "",
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_script_repo.py tests/test_screenwriter_graph.py -v`
Expected: PASS (все).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/script_repo.py backend/agents/content/factory/screenwriter_nodes.py backend/agents/content/factory/screenwriter_graph.py tests/test_script_repo.py
git commit -m "feat(screenwriter): save_scripts + граф load_brief→write→persist"
```

---

### Task B3: Репозиторий — choose / regenerate-mark / edit / lyrics

**Files:**
- Modify: `backend/agents/content/factory/script_repo.py`
- Test: `tests/test_script_repo.py`

**Interfaces:**
- Produces: `choose_script(*, session_factory, variant_group, script_id) -> None` (выбранный→chosen, остальные группы→discarded); `patch_script(*, session_factory, script_id, edits: dict) -> None` (пишет в `script_edited`); `set_lyrics_final(*, session_factory, script_id, lyrics: str) -> None` (пишет `lyrics_final`, status→`lyrics_ready`); `effective_script(row: ContentScript) -> Script` (script_edited если есть, иначе script).

Эти операции тестируются на in-memory SQLite-фикстуре сессии (существующий conftest-паттерн проекта — проверить `tests/conftest.py`; если фикстуры БД нет, использовать mock как в B2). Реализация — по образцу `storyboard_repo.load_approved` (select→мутация полей→commit).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_script_repo.py  (добавить)
from backend.agents.content.factory.script_repo import effective_script
from backend.agents.content.factory.script_schemas import Script, Beat


def test_effective_script_prefers_edited():
    base = Script(mode="sales_reels", topic="t", logline="orig", tone="w",
                  message="m", pain="p", beats=[Beat(index=0, purpose="p", action="a")])
    class Row:
        script = base.model_dump()
        script_edited = {**base.model_dump(), "logline": "правка"}
    assert effective_script(Row()).logline == "правка"


def test_effective_script_falls_back_to_script():
    base = Script(mode="sales_reels", topic="t", logline="orig", tone="w",
                  message="m", pain="p", beats=[Beat(index=0, purpose="p", action="a")])
    class Row:
        script = base.model_dump()
        script_edited = None
    assert effective_script(Row()).logline == "orig"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_script_repo.py -k effective_script -v`
Expected: FAIL с `ImportError: cannot import name 'effective_script'`.

- [ ] **Step 3: Write minimal implementation**

Добавить в `script_repo.py`:

```python
def effective_script(row) -> Script:
    """Возвращает актуальный Script: отредактированный (если есть) или исходный.

    Args:
        row: строка ContentScript.

    Returns:
        Script из script_edited, иначе из script.
    """
    data = row.script_edited if row.script_edited else row.script
    return Script.model_validate(data)


def choose_script(*, session_factory=get_session, variant_group: str, script_id: str) -> None:
    """Помечает выбранный вариант chosen, остальные в группе — discarded.

    Args:
        session_factory: фабрика сессии.
        variant_group: UUID группы вариантов.
        script_id: UUID выбранного варианта.
    """
    with session_factory() as s:
        rows = s.execute(
            select(ContentScript).where(
                ContentScript.variant_group == uuid.UUID(variant_group))
        ).scalars().all()
        for r in rows:
            r.status = "chosen" if str(r.id) == script_id else "discarded"
        s.commit()
    logger.info("script chosen: {} in group {}", script_id, variant_group)


def patch_script(*, session_factory=get_session, script_id: str, edits: dict) -> None:
    """Записывает ручные правки человека в script_edited (мержит поверх текущего).

    Args:
        session_factory: фабрика сессии.
        script_id: UUID варианта.
        edits: словарь изменённых полей Script (beats/logline/message/...).
    """
    with session_factory() as s:
        row = s.get(ContentScript, uuid.UUID(script_id))
        if row is None:
            return
        base = dict(row.script_edited or row.script)
        base.update(edits)
        row.script_edited = base
        s.commit()
    logger.info("script patched: {}", script_id)


def set_lyrics_final(*, session_factory=get_session, script_id: str, lyrics: str) -> None:
    """Фиксирует финальную лирику music_clip, статус → lyrics_ready.

    Args:
        session_factory: фабрика сессии.
        script_id: UUID варианта.
        lyrics: финальный текст песни (после ручной правки).
    """
    with session_factory() as s:
        row = s.get(ContentScript, uuid.UUID(script_id))
        if row is None:
            return
        row.lyrics_final = lyrics
        row.status = "lyrics_ready"
        s.commit()
    logger.info("lyrics_final set: {}", script_id)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_script_repo.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/script_repo.py tests/test_script_repo.py
git commit -m "feat(screenwriter): choose/patch/lyrics + effective_script"
```

---

## ФАЗА C — Интеграция с Режиссёром

### Task C1: build_director_prompt принимает script

**Files:**
- Modify: `backend/agents/content/factory/director_prompts.py:46-74`
- Test: `tests/test_director_with_script.py`

**Interfaces:**
- Consumes: `Script`/A2.
- Produces: `build_director_prompt(niche, topic, cast, subtitles_enabled, script=None, aspect_ratio="9:16")` — если `script` задан, добавляет секцию с logline/tone/pain/beats/message + инструкцию раскладывать beats дословно.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_director_with_script.py
from backend.agents.content.factory.director_prompts import build_director_prompt
from backend.agents.content.factory.schemas import HeroProfile
from backend.agents.content.factory.script_schemas import Beat, Script


def _cast():
    return [HeroProfile(name="Иван", appearance="крепкий мастер в синей робе, 40 лет, борода",
                        voice_desc="низкий", role="мастер")]


def test_prompt_without_script_is_backward_compatible():
    p = build_director_prompt("sto", "напоминания", _cast(), False)
    assert "напоминания" in p  # старое поведение сохранено


def test_prompt_with_script_injects_beats_and_message():
    sc = Script(mode="sales_reels", topic="напоминания", logline="AI снимает рутину",
                tone="тепло", message="доверь рутину агенту", pain="теряет клиентов",
                beats=[Beat(index=0, purpose="завязка", action="хаос заявок",
                            line="Опять забыл!", who=["мастер"])])
    p = build_director_prompt("sto", "напоминания", _cast(), False, script=sc)
    assert "AI снимает рутину" in p       # logline
    assert "доверь рутину агенту" in p    # message
    assert "Опять забыл!" in p            # реплика бита дословно
    assert "дословно" in p                # инструкция


def test_prompt_includes_aspect_ratio():
    p = build_director_prompt("sto", "t", _cast(), False, aspect_ratio="16:9")
    assert "16:9" in p
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_director_with_script.py -v`
Expected: FAIL (build_director_prompt не принимает `script`).

- [ ] **Step 3: Write minimal implementation**

Изменить сигнатуру и тело `build_director_prompt` в `director_prompts.py`. Добавить импорт `from backend.agents.content.factory.script_schemas import Script` вверху. Заменить функцию:

```python
def build_director_prompt(
    niche: str, topic: str, cast: list[HeroProfile], subtitles_enabled: bool,
    script: "Script | None" = None, aspect_ratio: str = "9:16",
) -> str:
    """Собирает user-промпт Режиссёра.

    Args:
        niche: ниша.
        topic: тема/рутина ролика.
        cast: труппа (роли для назначения в сцены).
        subtitles_enabled: нужны ли субтитры.
        script: готовый сценарий от Сценариста (None → Режиссёр выдумывает сам).
        aspect_ratio: ориентация кадра "9:16"|"16:9"|"1:1".

    Returns:
        User-промпт для llm_router.acomplete.
    """
    roster = "; ".join(f"{h.role} ({h.name}): {h.appearance}" for h in cast)
    roles_list = "; ".join(f'"{h.role}"' for h in cast)
    subs = "Заполни subtitle_ru для реплик." if subtitles_enabled else "Субтитры не нужны."
    orient = {"9:16": "вертикальный", "16:9": "горизонтальный", "1:1": "квадратный"}.get(
        aspect_ratio, "вертикальный")
    script_block = ""
    if script is not None:
        beats = "\n".join(
            f"  {b.index}. [{b.purpose}] {b.action}"
            + (f" — реплика: «{b.line}»" if b.line else "")
            + (f" (в кадре: {', '.join(b.who)})" if b.who else "")
            for b in script.beats
        )
        pain_line = f"Боль: {script.pain}\n" if script.pain else ""
        script_block = (
            f"\nГОТОВЫЙ СЦЕНАРИЙ (разложи его беты по кадрам, НЕ выдумывай новый сюжет):\n"
            f"Логлайн: {script.logline}\nТон: {script.tone}\n{pain_line}"
            f"Беты:\n{beats}\nФинальный посыл: {script.message}\n"
            f"Реплики бетов бери в dialogue сцен ДОСЛОВНО. Держи тон и посыл.\n"
        )
    return (
        f"Ниша: {niche}. Тема ролика: {topic}.\n"
        f"Ориентация кадра: {aspect_ratio} ({orient}).\n"
        f"Труппа (внешность для сцен): {roster}.\n"
        f"В cast_in_scene каждой сцены указывай ТОЛЬКО роли из этого списка, "
        f"дословно, без имени и скобок: {roles_list}.\n"
        f"{subs}\n{script_block}"
        f"Построй раскадровку 4-6 сцен. Соблюдай непрерывность сцен."
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_director_with_script.py -v`
Expected: PASS.
Также прогнать регресс: `python -m pytest tests/test_factory_production.py -v` — Expected: PASS (обратная совместимость).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/director_prompts.py tests/test_director_with_script.py
git commit -m "feat(director): build_director_prompt принимает script + aspect_ratio"
```

---

### Task C2: production_state + direct_storyboard_node + run() принимают script

**Files:**
- Modify: `backend/agents/content/factory/production_state.py` (поля `script`, `aspect_ratio`)
- Modify: `backend/agents/content/factory/production_nodes.py:169-220` (`direct_storyboard_node`)
- Modify: `backend/agents/content/factory/production_graph.py:43-70` (`run`)
- Test: `tests/test_director_with_script.py` (добавить узел-тест)

**Interfaces:**
- Consumes: `Script`/A2, `build_director_prompt`/C1.
- Produces: `direct_storyboard_node` читает `state["script"]`/`state["aspect_ratio"]` и передаёт в `build_director_prompt`; `production_graph.run(..., script=None, aspect_ratio="9:16")`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_director_with_script.py  (добавить)
import pytest
from backend.agents.content.factory.production_nodes import direct_storyboard_node
from backend.agents.content.factory.schemas import HeroProfile
from backend.agents.content.factory.script_schemas import Beat, Script


class _Router:
    def __init__(self, reply):
        self.reply = reply
        self.last_prompt = None

    async def acomplete(self, *, prompt, **kw):
        self.last_prompt = prompt
        return self.reply


@pytest.mark.asyncio
async def test_direct_storyboard_passes_script_into_prompt():
    import json
    brief_json = json.dumps({
        "world": "СТО, тёплый свет", "style_preset": "cinematic",
        "scenes": [{"index": 0, "visual_desc": "мастер у машины", "motion": "наезд",
                    "shot_type": "средний", "duration_sec": 2.5, "cast_in_scene": ["мастер"],
                    "dialogue": "Опять забыл!", "subtitle_ru": "", "sfx": None,
                    "continuity_from_prev": False, "last_frame_desc": ""}]})
    r = _Router(brief_json)
    sc = Script(mode="sales_reels", topic="t", logline="LOGLINE_MARKER", tone="тепло",
                message="m", pain="боль", beats=[Beat(index=0, purpose="завязка", action="a")])
    state = {"niche": "sto", "topic": "t", "provider": "grok", "forced_topic": None,
             "plan_id": None, "subtitles_enabled": False,
             "cast": [HeroProfile(name="И", appearance="крепкий мастер в робе, борода, 40",
                                  voice_desc="низкий", role="мастер")],
             "brief": None, "scene_prompts": [], "validation_attempts": 0, "errors": [],
             "storyboard_id": None, "script": sc, "aspect_ratio": "9:16"}
    await direct_storyboard_node(state, router=r)
    assert "LOGLINE_MARKER" in r.last_prompt
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_director_with_script.py -k passes_script -v`
Expected: FAIL (KeyError `script` или промпт без маркера).

- [ ] **Step 3: Write minimal implementation**

В `production_state.py` в `ProductionState` добавить два поля:
```python
    script: "Script | None"
    aspect_ratio: str
```
и импорт `from backend.agents.content.factory.script_schemas import Script` (под `TYPE_CHECKING` не нужно — TypedDict вычисляется лениво, но для чистоты добавить обычный импорт).

В `production_nodes.py` `direct_storyboard_node` — заменить строку сборки `base_prompt`:
```python
    base_prompt = build_director_prompt(
        state["niche"], state["topic"], state["cast"], state["subtitles_enabled"],
        script=state.get("script"), aspect_ratio=state.get("aspect_ratio", "9:16"),
    )
```

В `production_graph.py` `run` — добавить параметры и в `initial`:
```python
async def run(
    *, niche: str, provider: str = "grok", forced_topic: str | None = None,
    subtitles_enabled: bool = False, script=None, aspect_ratio: str = "9:16",
    router=None, session_factory=None,
) -> dict:
    ...
    initial: ProductionState = {
        "niche": niche, "topic": "", "provider": provider,
        "forced_topic": forced_topic, "plan_id": None,
        "subtitles_enabled": subtitles_enabled, "cast": [], "brief": None,
        "scene_prompts": [], "validation_attempts": 0, "errors": [],
        "storyboard_id": None, "script": script, "aspect_ratio": aspect_ratio,
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_director_with_script.py tests/test_factory_production.py -v`
Expected: PASS (новый тест + регресс).

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/production_state.py backend/agents/content/factory/production_nodes.py backend/agents/content/factory/production_graph.py tests/test_director_with_script.py
git commit -m "feat(director): проброс script + aspect_ratio через граф B1"
```

---

## ФАЗА D — Ориентация сквозь линию (сначала, т.к. music_clip зависит от неё)

### Task D1: norm_target(aspect_ratio) в монтажёре

**Files:**
- Modify: `backend/agents/content/factory/assembler.py:17-49`
- Test: `tests/test_aspect_ratio.py`

**Interfaces:**
- Produces: `norm_target(aspect_ratio: str) -> str` (возвращает ffmpeg-vf строку с нужным WxH); `build_norm_cmd(src, dest, *, muted, aspect_ratio="9:16")`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_aspect_ratio.py
from backend.agents.content.factory.assembler import norm_target, build_norm_cmd


def test_norm_target_vertical():
    assert "720:1280" in norm_target("9:16")


def test_norm_target_horizontal():
    assert "1280:720" in norm_target("16:9")


def test_norm_target_square():
    assert "1080:1080" in norm_target("1:1")


def test_build_norm_cmd_uses_aspect():
    cmd = build_norm_cmd("in.mp4", "out.mp4", muted=False, aspect_ratio="16:9")
    assert any("1280:720" in a for a in cmd)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_aspect_ratio.py -v`
Expected: FAIL с `ImportError: norm_target`.

- [ ] **Step 3: Write minimal implementation**

В `assembler.py` заменить константу `NORM_TARGET` на функцию (оставить старое имя как дефолт-вертикаль для обратной совместимости других вызовов):

```python
_ASPECT_WH = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (1080, 1080)}


def norm_target(aspect_ratio: str = "9:16") -> str:
    """Строит ffmpeg-vf нормализации под целевую ориентацию.

    Args:
        aspect_ratio: "9:16"|"16:9"|"1:1" (иначе — вертикаль по умолчанию).

    Returns:
        Строка vf (scale+pad+setsar+fps+format).
    """
    w, h = _ASPECT_WH.get(aspect_ratio, (720, 1280))
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30,format=yuv420p"
    )


# обратная совместимость: дефолтная вертикаль
NORM_TARGET = norm_target("9:16")
```

Обновить `build_norm_cmd` — принять `aspect_ratio` и строить `vf` из `norm_target`:

```python
def build_norm_cmd(src: str, dest: str, *, muted: bool, aspect_ratio: str = "9:16") -> list[str]:
    """Строит ffmpeg-команду нормализации одной сцены.

    Args:
        src: путь к исходному mp4 сцены.
        dest: путь для нормализованного клипа.
        muted: True → звук клипа заменяется тишиной.
        aspect_ratio: целевая ориентация.

    Returns:
        Список аргументов ffmpeg.
    """
    vf = f"{norm_target(aspect_ratio)},tpad=stop_mode=clone:stop_duration={PAD}"
    # ... остальное тело без изменений (muted-ветка и обычная)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_aspect_ratio.py tests/test_factory_production.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/assembler.py tests/test_aspect_ratio.py
git commit -m "feat(assembler): norm_target(aspect_ratio) вместо хардкода 720:1280"
```

---

### Task D2: Проброс aspect_ratio в assembly_nodes

**Files:**
- Modify: `backend/agents/content/factory/assembly_nodes.py` (передать `aspect_ratio` в `build_norm_cmd`)
- Modify: `backend/agents/content/factory/media_state.py` (поле `aspect_ratio` если нужно), `generator_graph.py` (проброс в стейт)
- Test: `tests/test_aspect_ratio.py` (добавить узел-тест)

**Interfaces:**
- Consumes: `norm_target`/`build_norm_cmd`/D1.
- Produces: `assemble_node` читает `state["aspect_ratio"]` (дефолт "9:16") и прокидывает в `build_norm_cmd`.

**Note:** сначала прочитать `assembly_nodes.py` целиком и `media_state.py` — найти точку вызова `build_norm_cmd` и добавить `aspect_ratio=state.get("aspect_ratio", "9:16")`. Добавить `aspect_ratio` в `GeneratorState`/`MediaState` с дефолтом. Тест — мок `run`, проверить что переданный размер соответствует.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_aspect_ratio.py  (добавить — подстроить под фактический контракт assemble_node после чтения файла)
# Проверяет, что при aspect_ratio="1:1" в ffmpeg-нормализацию уходит 1080:1080.
```

- [ ] **Step 2-5:** прочитать файл, реализовать проброс, прогнать `tests/test_aspect_ratio.py` + `tests/test_factory_production.py`, коммит `feat(assembly): проброс aspect_ratio в нормализацию сцен`.

---

## ФАЗА E — music_clip e2e (посценный липсинк)

### Task E1: Сегментация трека для липсинка

**Files:**
- Modify: `backend/agents/content/factory/assembler.py` (или `media_clients.py`) — функция вырезки сегмента.
- Test: `tests/test_music_clip_lipsync.py`

**Interfaces:**
- Produces: `build_segment_cmd(src: str, start: float, dur: float, dest: str) -> list[str]` — ffmpeg-команда вырезки отрезка трека (для входа в Kling Avatar).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_music_clip_lipsync.py
from backend.agents.content.factory.assembler import build_segment_cmd


def test_segment_cmd_has_ss_and_t():
    cmd = build_segment_cmd("track.mp3", 4.0, 2.5, "seg.mp3")
    assert "-ss" in cmd and "4.0" in " ".join(map(str, cmd))
    assert "-t" in cmd and "2.5" in " ".join(map(str, cmd))
    assert cmd[-1] == "seg.mp3"
```

- [ ] **Step 2: Run to fail; Step 3: реализовать:**

```python
def build_segment_cmd(src: str, start: float, dur: float, dest: str) -> list[str]:
    """Вырезает сегмент аудиотрека (вход для Kling-липсинка поющей сцены).

    Args:
        src: путь к цельному треку Suno.
        start: начало сегмента (сек).
        dur: длительность сегмента (сек).
        dest: путь для сегмента.

    Returns:
        Список аргументов ffmpeg.
    """
    return ["ffmpeg", "-y", "-ss", str(start), "-t", str(dur), "-i", src,
            "-c:a", "aac", "-b:a", "192k", dest]
```

- [ ] **Step 4-5:** прогнать тест, коммит `feat(music_clip): вырезка сегмента трека для липсинка`.

---

### Task E2: music_clip производство — трек ведёт, поющие сцены → Kling, немые → text-to-video, финал = цельный трек

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (ветка music_clip: поющие сцены через Kling с сегментом, немые — text-to-video)
- Modify: `backend/agents/content/factory/assembly_nodes.py` (для music_clip основная дорожка — цельный трек, не микс)
- Test: `tests/test_music_clip_lipsync.py`

**Note:** это самая сложная задача — требует чтения `media_nodes.py` и `assembly_nodes.py` целиком перед реализацией. Разбить на под-шаги при исполнении: (1) детектор режима music_clip в стейте; (2) выбор провайдера сцены по `sung_on_screen`; (3) в монтаже — подмешать цельный трек Suno как основную дорожку (переиспользовать существующий music-mix, но source = `track_url`-файл, а не Suno-фон). Тесты — мок медиа-клиентов, проверить маршрутизацию сцены (поющая→Kling-путь с сегментом, немая→veo/seedance-путь) и что в финал идёт цельный трек.

- [ ] **Steps:** TDD-цикл с моками медиа-клиентов; коммит `feat(music_clip): посценный липсинк (Kling для поющих) + цельный трек в финале`.

---

## ФАЗА F — API и админка

### Task F1: API-роутер /screenwriter

**Files:**
- Create: `backend/api/screenwriter.py`
- Modify: `backend/main.py:9,55` (импорт + include_router)
- Test: `tests/test_screenwriter_api.py`

**Interfaces:**
- Consumes: `screenwriter_graph.run`/B2, `script_repo`/B3, `production_graph.run`/C2, `generate_music_suno`/media_clients.
- Produces: роутер с эндпоинтами `POST /scripts`, `POST /scripts/{variant_group}/choose`, `POST /scripts/{variant_group}/regenerate`, `PATCH /scripts/{script_id}`, `POST /scripts/{script_id}/lyrics`, `POST /scripts/{script_id}/produce`, `GET /scripts`. Паттерн — `get_db` Depends из `content.py`, Pydantic-модели вход/выход.

- [ ] **Step 1: Write the failing test** — TestClient, мок `screenwriter_graph.run` через monkeypatch, проверить `POST /scripts` возвращает `variant_group` + 3 script; `POST /choose` меняет статус; `PATCH` пишет edits; невалидный mode → 422/400; `GET /scripts` отдаёт список.

```python
# tests/test_screenwriter_api.py — скелет
from fastapi.testclient import TestClient
from backend.main import app


def test_post_scripts_returns_three(monkeypatch):
    async def _fake_run(**kw):
        return {"variant_group": "vg-1",
                "scripts": [__import__("backend.agents.content.factory.script_schemas",
                            fromlist=["Script"]).Script(
                    mode="sales_reels", topic="t", logline="l", tone="w", message="m",
                    pain="p", beats=[{"index": 0, "purpose": "p", "action": "a"}])] * 3}
    monkeypatch.setattr("backend.api.screenwriter.screenwriter_run", _fake_run)
    c = TestClient(app)
    r = c.post("/screenwriter/scripts", json={"mode": "sales_reels", "topic": "t", "aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert len(r.json()["scripts"]) == 3
```

- [ ] **Step 2-5:** реализовать роутер (тонкий, оркестрация; вся логика — в graph/repo), зарегистрировать в main.py, прогнать тесты, коммит `feat(api): роутер /screenwriter (scripts/choose/regenerate/patch/lyrics/produce)`.

**Реализация produce:** читает chosen-строку → `effective_script` → если music_clip и `lyrics_final` есть → `generate_music_suno` → сохранить `track_url` → `production_graph.run(niche=..., script=eff_script, aspect_ratio=eff_script.aspect_ratio)` → далее существующая B2a/B2b линия. Для music_clip трек передаётся в линию как основная дорожка (через стейт).

---

### Task F2: Streamlit-страница «Сценарист / Фабрика»

**Files:**
- Create/Modify: админ-страница Streamlit (путь определить разведкой — `grep -rl "st.set_page_config\|st.title" --include='*.py'`; вероятно `streamlit_app/` или `admin/`).
- Test: manual (Streamlit UI не юнит-тестируется; логика уже в API).

**Interfaces:**
- Consumes: эндпоинты `/screenwriter/*` через `requests`/`httpx` к backend (тонкий UI, толстый API).

- [ ] **Step 1:** разведка — найти как устроены существующие Streamlit-страницы (Inbox/Hunter), скопировать паттерн вызова API.
- [ ] **Step 2:** форма: `st.selectbox(mode из MODES)` + `st.radio(aspect_ratio: 9:16/16:9/1:1)` + `st.text_area(topic)` → кнопка → `POST /scripts`.
- [ ] **Step 3:** 3 карточки (logline+tone+beats) с `st.button("Выбрать")` / `st.button("Перегенерировать всё")`.
- [ ] **Step 4:** после выбора — редактируемые `st.text_input` для logline/message и `st.text_area` для реплик битов → `PATCH`. Для music_clip — `st.text_area(lyrics_final)` (правится руками) + «Переписать Сценаристом» + «Сгенерировать трек».
- [ ] **Step 5:** «Запустить производство» → `POST /produce` → показ ссылки на результат. Коммит `feat(admin): страница Сценарист/Фабрика (форма→карточки→правка→запуск)`.

---

## ФАЗА G — Приёмка на VPS

### Task G1: Миграция на прод + e2e из админки

- [ ] **Step 1:** применить миграцию `20260708_1200` на прод-БД VPS (`alembic upgrade head` в контейнере backend).
- [ ] **Step 2:** проверить наличие libass в боевом ffmpeg (`ffmpeg -filters | grep subtitles`) — нужно для субтитров; если нет — задача пересборки образа.
- [ ] **Step 3:** e2e из боевой админки: sales_reels в 9:16 (регресс) + music_clip в 16:9 с поющей сценой → ролик собран.
- [ ] **Step 4:** зафиксировать результат в память (`snapshot-session`).

---

## Self-Review

**Spec coverage (проверка по секциям спеки):**
- С1 Реестр режимов → Task A1 ✓ (6 режимов, ad_custom включён)
- С2 Схема Script → Task A2 ✓ (Beat/MusicBrief/Script, sung_on_screen, aspect_ratio)
- С2 validate_script → Task A3 ✓
- С3 Граф + узлы → Task A4/A5/B2 ✓
- С3 Модель content_scripts + статусы → Task B1 ✓ (script_edited, lyrics_final, track_url)
- С3 human-gate (choose/regenerate/edit/lyrics) → Task B3 + F1 ✓
- С4 API-эндпоинты → Task F1 ✓ (все 7)
- С4 Режиссёр script=None обратная совместимость → Task C1/C2 ✓
- С4 UI с ручной правкой текста → Task F2 ✓
- С5 music_clip e2e (Suno + посценный липсинк) → Task E1/E2 ✓
- С6 Ориентация сквозь линию → Task D1/D2 + C1/C2 ✓ (norm_target, промпт, проброс)
- Приёмка VPS → Task G1 ✓

**Placeholder scan:** Задачи A1–D1, C1–C2, E1, F1 содержат полный код. D2/E2/F2/G1 — намеренно оставлены как «разведка+реализация» с указанием точных файлов и под-шагов, ПОТОМУ ЧТО требуют предварительного чтения крупных существующих файлов (`assembly_nodes.py`, `media_nodes.py`, Streamlit-страниц), которые не были прочитаны целиком при написании плана. При исполнении этих задач ПЕРВЫМ шагом читать указанный файл целиком, затем писать тест. Это не плейсхолдер логики, а явная инструкция разведки — иначе код содержал бы догадки о неизвестном контракте.

**Type consistency:** `Script`/`Beat`/`MusicBrief` — единые имена во всех задачах. `variant_group: str` наружу (API/repo), `uuid.UUID` в БД — конверсия в repo. `norm_target(aspect_ratio)` — единое имя (D1→D2). `effective_script` (B3→F1). `screenwriter_run` — алиас импорта `screenwriter_graph.run` в F1 (для monkeypatch).

**Порядок фаз:** A(ядро)→B(персист)→C(Режиссёр)→D(ориентация)→E(music_clip)→F(API/UI)→G(VPS). D перед E намеренно: music_clip использует norm_target. E2/F2 крупные — при исполнении дробить.
