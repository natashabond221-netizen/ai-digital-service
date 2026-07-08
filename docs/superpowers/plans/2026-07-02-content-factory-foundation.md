# Content Factory — Foundation (Этапы 1–2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Заложить фундамент мульти-агентной контент-фабрики — storyboard-схемы, 4 таблицы памяти с петлёй обучения, валидатор схемы (инвариант GEST) и граф Планёра (Граф A).

**Architecture:** Pydantic-схемы `VideoBrief`/`Scene`/`HeroProfile` как единый контракт данных. Четыре SQLAlchemy-модели памяти (`content_heroes`, `prompt_library`, `content_plan`, `content_feedback`) + Alembic-миграция. Детерминированный валидатор storyboard (отклоняет невалидные брифы до генерации). Граф Планёра на LangGraph (`plan_week → persist_plan`) с partial-инъекцией зависимостей — паттерн существующего [graph.py](../../../backend/agents/content/graph.py). Производственная линия, петля обучения и UI — отдельные планы после этого фундамента.

**Tech Stack:** Python 3.11, Pydantic v2, SQLAlchemy 2.0 (`Mapped[]`), Alembic, LangGraph, pytest, loguru.

**Спека:** [docs/superpowers/specs/2026-07-02-content-factory-design.md](../specs/2026-07-02-content-factory-design.md)

## Global Constraints

- Type hinting обязателен; docstrings Google Style (правило CLAUDE.md).
- Никаких API-ключей в коде — только через env/settings.
- try-except вокруг всех сетевых вызовов; система не падает при недоступности стороннего API.
- Логирование каждого шага агента через `loguru` (Input → Reasoning → Tool Call → Output).
- Все новые файлы контент-фабрики живут под `backend/agents/content/factory/`.
- Ниша — параметр, не хардкод. Никаких захардкоженных промптов визуала.
- Alembic: UUID PK через `server_default=func.gen_random_uuid()`, `created_at` через `server_default=func.now()` — паттерн [20260629_1200_content_drafts.py](../../../alembic/versions/20260629_1200_content_drafts.py).
- Последняя ревизия Alembic = `20260629_1200`; новая миграция наследуется от неё.
- Тесты async-узлов — через `asyncio.run` + `AsyncMock`; sync-узлы БД — напрямую с фабрикой-моком (паттерн [test_content_nodes.py](../../../tests/test_content_nodes.py)).

---

## File Structure

- `backend/agents/content/factory/__init__.py` — маркер пакета.
- `backend/agents/content/factory/schemas.py` — Pydantic `HeroProfile`, `Scene`, `VideoBrief`.
- `backend/agents/content/factory/validation.py` — детерминированный валидатор storyboard.
- `backend/agents/content/factory/planner_state.py` — TypedDict-стейт графа Планёра.
- `backend/agents/content/factory/planner_prompts.py` — промпт Планёра (адаптивный по нише).
- `backend/agents/content/factory/planner_nodes.py` — узлы `plan_week`, `persist_plan`.
- `backend/agents/content/factory/planner_graph.py` — сборка графа Планёра + `run()`.
- `backend/db/models.py` (modify) — 4 новые модели памяти.
- `alembic/versions/20260702_1200_content_factory_memory.py` — миграция 4 таблиц.
- Тесты: `tests/test_factory_schemas.py`, `tests/test_factory_validation.py`, `tests/test_factory_memory_models.py`, `tests/test_factory_planner.py`.

---

## Task 1: Storyboard-схемы (Pydantic)

**Files:**
- Create: `backend/agents/content/factory/__init__.py`
- Create: `backend/agents/content/factory/schemas.py`
- Test: `tests/test_factory_schemas.py`

**Interfaces:**
- Produces:
  - `HeroProfile(name: str, appearance: str, voice_desc: str, ref_image_path: str | None = None)`
  - `Scene(index: int, visual_desc: str, motion: str, shot_type: str, duration_sec: float, dialogue: str | None, subtitle_ru: str, sfx: str | None, continuity_from_prev: bool, last_frame_desc: str)`
  - `VideoBrief(niche: str, topic: str, hero: HeroProfile, world: str, style_preset: str, subtitles_enabled: bool, scenes: list[Scene])`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_schemas.py
import pytest
from pydantic import ValidationError
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _scene(**over):
    base = dict(index=0, visual_desc="машина въезжает в бокс", motion="камера вслед",
                shot_type="общий", duration_sec=2.5, dialogue=None, subtitle_ru="",
                sfx=None, continuity_from_prev=False, last_frame_desc="машина в боксе")
    base.update(over)
    return Scene(**base)


def test_scene_roundtrips_all_fields():
    s = _scene(dialogue="Привет", subtitle_ru="Привет", continuity_from_prev=True)
    assert s.index == 0 and s.duration_sec == 2.5
    assert s.continuity_from_prev is True
    assert s.subtitle_ru == "Привет"


def test_videobrief_nests_hero_and_scenes():
    hero = HeroProfile(name="Мастер", appearance="мужчина 40 лет, синяя роба",
                       voice_desc="низкий спокойный")
    brief = VideoBrief(niche="sto", topic="агент-напоминалка о ТО", hero=hero,
                       world="автосервис, тёплый свет", style_preset="cinematic",
                       subtitles_enabled=True, scenes=[_scene()])
    assert brief.hero.name == "Мастер"
    assert brief.scenes[0].index == 0
    assert brief.subtitles_enabled is True


def test_hero_ref_image_optional():
    h = HeroProfile(name="X", appearance="y", voice_desc="z")
    assert h.ref_image_path is None


def test_scene_requires_duration():
    with pytest.raises(ValidationError):
        Scene(index=0, visual_desc="a", motion="b", shot_type="общий",
              dialogue=None, subtitle_ru="", sfx=None,
              continuity_from_prev=False, last_frame_desc="c")  # нет duration_sec
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_schemas.py -v`
Expected: FAIL — `ModuleNotFoundError: backend.agents.content.factory.schemas`

- [ ] **Step 3: Создать пакет и схемы**

```python
# backend/agents/content/factory/__init__.py
"""Мульти-агентная контент-фабрика: схемы, память, валидатор, графы."""
```

```python
# backend/agents/content/factory/schemas.py
"""Storyboard-схемы контент-фабрики (Pydantic v2).

Единый контракт данных между Режиссёром (заполняет), Промпт-инженером
(читает) и валидатором. Уровни: VideoBrief (весь ролик) → Scene (одна сцена).
См. спеку 2026-07-02-content-factory-design.md.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class HeroProfile(BaseModel):
    """Сквозной герой ролика для консистентности между сценами.

    Attributes:
        name: имя героя.
        appearance: толстое описание внешности (50-80 слов), вставляется
            verbatim в промпт каждой сцены (паттерн KupkaProd).
        voice_desc: тембр/манера речи для TTS.
        ref_image_path: путь к reference-кадру («паспортное фото»), first-frame.
    """

    name: str
    appearance: str
    voice_desc: str
    ref_image_path: str | None = None


class Scene(BaseModel):
    """Одна сцена раскадровки (~2-3 сек).

    Attributes:
        index: порядковый номер сцены (с 0).
        visual_desc: что в кадре.
        motion: движение камеры/объекта.
        shot_type: масштаб плана (крупный | средний | общий).
        duration_sec: длительность для монтажёра.
        dialogue: реплика героя для липсинка (None — без речи).
        subtitle_ru: русская подпись; рисуется только при subtitles_enabled.
        sfx: звук/эффект (None — тишина/только реплика).
        continuity_from_prev: флаг стыковки last-frame→first-frame (движение).
        last_frame_desc: чем кончается сцена — наследуется в промпт следующей.
    """

    index: int
    visual_desc: str
    motion: str
    shot_type: str
    duration_sec: float = Field(gt=0)
    dialogue: str | None = None
    subtitle_ru: str = ""
    sfx: str | None = None
    continuity_from_prev: bool = False
    last_frame_desc: str = ""


class VideoBrief(BaseModel):
    """Бриф всего ролика — заполняет Режиссёр один раз.

    Attributes:
        niche: ниша/тема (адаптивность; параметр, не хардкод).
        topic: рутина/тема ролика.
        hero: сквозной герой.
        world: локация/свет/палитра — verbatim в каждую сцену.
        style_preset: стиль (cinematic | realistic | ...).
        subtitles_enabled: тумблер прожига русских субтитров.
        scenes: список сцен (4-6).
    """

    niche: str
    topic: str
    hero: HeroProfile
    world: str
    style_preset: str
    subtitles_enabled: bool = False
    scenes: list[Scene] = Field(default_factory=list)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_schemas.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/__init__.py backend/agents/content/factory/schemas.py tests/test_factory_schemas.py
git commit -m "feat(content-factory): storyboard-схемы VideoBrief/Scene/HeroProfile

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 2: Валидатор storyboard (инвариант GEST)

**Files:**
- Create: `backend/agents/content/factory/validation.py`
- Test: `tests/test_factory_validation.py`

**Interfaces:**
- Consumes: `VideoBrief`, `Scene`, `HeroProfile` из Task 1.
- Produces:
  - `class StoryboardError(ValueError)`
  - `validate_brief(brief: VideoBrief) -> list[str]` — возвращает список ошибок (пустой = валиден).
  - `assert_valid_brief(brief: VideoBrief) -> None` — бросает `StoryboardError` при непустом списке.

Правила (детерминированные, до дорогой генерации):
1. Есть 1..8 сцен.
2. `scene.index` идут подряд с 0 без пропусков.
3. Каждая `duration_sec > 0` (гарантируется схемой, но проверяем и суммарный хронометраж ≤ 60 сек).
4. `continuity_from_prev=True` запрещён у первой сцены (index 0 — стыковаться не с чем).
5. Если у сцены `continuity_from_prev=True`, у предыдущей сцены `last_frame_desc` непустой.
6. `hero.appearance` не короче 20 символов (толстое описание — иначе рассинхрон героя).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_validation.py
import pytest
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.validation import (
    validate_brief, assert_valid_brief, StoryboardError,
)


def _hero():
    return HeroProfile(name="Мастер",
                       appearance="мужчина 40 лет в синей робе, короткая борода, серьёзный взгляд",
                       voice_desc="низкий")


def _scene(index, **over):
    base = dict(index=index, visual_desc="v", motion="m", shot_type="общий",
                duration_sec=2.5, dialogue=None, subtitle_ru="", sfx=None,
                continuity_from_prev=False, last_frame_desc="конец сцены")
    base.update(over)
    return Scene(**base)


def _brief(scenes, **over):
    base = dict(niche="sto", topic="ТО", hero=_hero(), world="сервис",
                style_preset="cinematic", subtitles_enabled=False, scenes=scenes)
    base.update(over)
    return VideoBrief(**base)


def test_valid_brief_passes():
    b = _brief([_scene(0), _scene(1, continuity_from_prev=True)])
    assert validate_brief(b) == []
    assert_valid_brief(b)  # не бросает


def test_no_scenes_is_error():
    assert any("сцен" in e.lower() for e in validate_brief(_brief([])))


def test_index_gap_is_error():
    errs = validate_brief(_brief([_scene(0), _scene(2)]))
    assert any("index" in e.lower() for e in errs)


def test_continuity_on_first_scene_is_error():
    errs = validate_brief(_brief([_scene(0, continuity_from_prev=True)]))
    assert any("перв" in e.lower() for e in errs)


def test_continuity_without_prev_last_frame_is_error():
    errs = validate_brief(_brief([
        _scene(0, last_frame_desc=""),
        _scene(1, continuity_from_prev=True),
    ]))
    assert any("last_frame" in e.lower() for e in errs)


def test_thin_hero_appearance_is_error():
    b = _brief([_scene(0)])
    b.hero.appearance = "мужчина"
    assert any("appearance" in e.lower() for e in validate_brief(b))


def test_total_duration_over_60s_is_error():
    scenes = [_scene(i) for i in range(30)]  # 30 * 2.5 = 75s
    assert any("хронометраж" in e.lower() for e in validate_brief(_brief(scenes)))


def test_assert_raises_on_invalid():
    with pytest.raises(StoryboardError):
        assert_valid_brief(_brief([]))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_validation.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.validation`

- [ ] **Step 3: Написать валидатор**

```python
# backend/agents/content/factory/validation.py
"""Детерминированный валидатор storyboard (инвариант GEST).

LLM решает ЧТО снять, backend проверяет, что РАЗРЕШЕНО — невалидный бриф
отклоняется ДО дорогой генерации, не жжёт кредиты. Ошибки — списком строк,
чтобы Режиссёр мог перегенерировать с фидбэком.
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import VideoBrief

MAX_SCENES = 8
MAX_TOTAL_SEC = 60.0
MIN_HERO_APPEARANCE = 20


class StoryboardError(ValueError):
    """Бриф не прошёл валидацию (см. .args[0] — список причин)."""


def validate_brief(brief: VideoBrief) -> list[str]:
    """Проверяет бриф по детерминированным правилам continuity/хронометража.

    Args:
        brief: storyboard-бриф от Режиссёра.

    Returns:
        Список человекочитаемых ошибок; пустой список = бриф валиден.
    """
    errors: list[str] = []
    scenes = brief.scenes

    if not (1 <= len(scenes) <= MAX_SCENES):
        errors.append(f"Ожидалось 1..{MAX_SCENES} сцен, получено {len(scenes)}")

    for pos, sc in enumerate(scenes):
        if sc.index != pos:
            errors.append(f"scene index должен идти подряд с 0: позиция {pos} имеет index={sc.index}")
        if sc.continuity_from_prev and pos == 0:
            errors.append("continuity_from_prev запрещён у первой сцены (стыковаться не с чем)")
        if sc.continuity_from_prev and pos > 0 and not scenes[pos - 1].last_frame_desc.strip():
            errors.append(f"сцена {pos}: continuity_from_prev=True, но у предыдущей пустой last_frame_desc")

    total = sum(sc.duration_sec for sc in scenes)
    if total > MAX_TOTAL_SEC:
        errors.append(f"суммарный хронометраж {total:.1f}s превышает лимит {MAX_TOTAL_SEC:.0f}s")

    if len(brief.hero.appearance.strip()) < MIN_HERO_APPEARANCE:
        errors.append(f"hero.appearance слишком короткий (<{MIN_HERO_APPEARANCE} симв.) — будет рассинхрон героя")

    return errors


def assert_valid_brief(brief: VideoBrief) -> None:
    """Бросает StoryboardError, если бриф невалиден.

    Args:
        brief: storyboard-бриф.

    Raises:
        StoryboardError: если validate_brief вернул непустой список.
    """
    errors = validate_brief(brief)
    if errors:
        raise StoryboardError(errors)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_validation.py -v`
Expected: PASS (8 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/validation.py tests/test_factory_validation.py
git commit -m "feat(content-factory): валидатор storyboard (инвариант GEST)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 3: Модели памяти (4 таблицы) + миграция

**Files:**
- Modify: `backend/db/models.py` (добавить в конец, после `ContentDraft`)
- Create: `alembic/versions/20260702_1200_content_factory_memory.py`
- Test: `tests/test_factory_memory_models.py`

**Interfaces:**
- Produces SQLAlchemy-модели (все с `id` UUID PK, `created_at`):
  - `ContentHero(niche, name, appearance, voice_desc, ref_image_path)`
  - `PromptLibrary(provider, scene_type, prompt_template, rating, example_result)`
  - `ContentPlan(niche, topic, status, scheduled_date)`
  - `ContentFeedback(draft_id, niche, topic, views, likes, comments, saves, watch_time, verdict, linked_hero_id, linked_prompt_ids)`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_memory_models.py
from backend.db.models import ContentHero, PromptLibrary, ContentPlan, ContentFeedback


def test_content_hero_columns():
    cols = set(ContentHero.__table__.columns.keys())
    assert {"id", "created_at", "niche", "name", "appearance",
            "voice_desc", "ref_image_path"} <= cols
    assert ContentHero.__tablename__ == "content_heroes"


def test_prompt_library_columns():
    cols = set(PromptLibrary.__table__.columns.keys())
    assert {"id", "created_at", "provider", "scene_type",
            "prompt_template", "rating", "example_result"} <= cols
    assert PromptLibrary.__tablename__ == "prompt_library"


def test_content_plan_columns():
    cols = set(ContentPlan.__table__.columns.keys())
    assert {"id", "created_at", "niche", "topic", "status", "scheduled_date"} <= cols
    assert ContentPlan.__tablename__ == "content_plan"


def test_content_feedback_columns():
    cols = set(ContentFeedback.__table__.columns.keys())
    assert {"id", "created_at", "draft_id", "niche", "topic", "views", "likes",
            "comments", "saves", "watch_time", "verdict",
            "linked_hero_id", "linked_prompt_ids"} <= cols
    assert ContentFeedback.__tablename__ == "content_feedback"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_memory_models.py -v`
Expected: FAIL — `ImportError: cannot import name 'ContentHero'`

- [ ] **Step 3: Добавить модели в models.py**

Добавить в конец `backend/db/models.py` (после класса `ContentDraft`). Импорты `uuid`, `datetime`, `Mapped`, `mapped_column`, `String`, `Text`, `Integer`, `Float`, `Date`, `DateTime`, `func`, `JSONB`, `UUID` уже используются в файле — если `Integer`/`Float`/`Date` не импортированы, добавить их в существующий `from sqlalchemy import ...`.

```python
class ContentHero(Base):
    """Сквозной герой ниши — переиспользуется во всех роликах ниши."""

    __tablename__ = "content_heroes"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    appearance: Mapped[str] = mapped_column(Text, nullable=False)
    voice_desc: Mapped[str] = mapped_column(Text, nullable=False)
    ref_image_path: Mapped[str | None] = mapped_column(Text)


class PromptLibrary(Base):
    """Проверенные промпты по провайдеру/типу сцены с рейтингом (петля обучения)."""

    __tablename__ = "prompt_library"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    provider: Mapped[str] = mapped_column(String(64), nullable=False)
    scene_type: Mapped[str] = mapped_column(String(64), nullable=False)
    prompt_template: Mapped[str] = mapped_column(Text, nullable=False)
    rating: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    example_result: Mapped[str | None] = mapped_column(Text)


class ContentPlan(Base):
    """План недели: темы (рутины ниши) со статусом производства."""

    __tablename__ = "content_plan"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="planned")
    scheduled_date: Mapped[date | None] = mapped_column(Date)


class ContentFeedback(Base):
    """Обратная связь по снятому ролику — топливо петли обучения."""

    __tablename__ = "content_feedback"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    views: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    likes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    comments: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    saves: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    watch_time: Mapped[float] = mapped_column(Float, nullable=False, server_default="0")
    verdict: Mapped[str | None] = mapped_column(String(16))
    linked_hero_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    linked_prompt_ids: Mapped[list | None] = mapped_column(JSONB)
```

Если в шапке `models.py` нет `date` из `datetime` — добавить `from datetime import datetime, date`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_memory_models.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Написать миграцию**

```python
# alembic/versions/20260702_1200_content_factory_memory.py
"""content factory memory tables

Revision ID: 20260702_1200
Revises: 20260629_1200
Create Date: 2026-07-02

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260702_1200"
down_revision = "20260629_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "content_heroes",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("appearance", sa.Text, nullable=False),
        sa.Column("voice_desc", sa.Text, nullable=False),
        sa.Column("ref_image_path", sa.Text),
    )
    op.create_table(
        "prompt_library",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("provider", sa.String(64), nullable=False),
        sa.Column("scene_type", sa.String(64), nullable=False),
        sa.Column("prompt_template", sa.Text, nullable=False),
        sa.Column("rating", sa.Integer, nullable=False, server_default="0"),
        sa.Column("example_result", sa.Text),
    )
    op.create_table(
        "content_plan",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="planned"),
        sa.Column("scheduled_date", sa.Date),
    )
    op.create_table(
        "content_feedback",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("draft_id", UUID(as_uuid=True)),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("views", sa.Integer, nullable=False, server_default="0"),
        sa.Column("likes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("comments", sa.Integer, nullable=False, server_default="0"),
        sa.Column("saves", sa.Integer, nullable=False, server_default="0"),
        sa.Column("watch_time", sa.Float, nullable=False, server_default="0"),
        sa.Column("verdict", sa.String(16)),
        sa.Column("linked_hero_id", UUID(as_uuid=True)),
        sa.Column("linked_prompt_ids", JSONB),
    )


def downgrade() -> None:
    op.drop_table("content_feedback")
    op.drop_table("content_plan")
    op.drop_table("prompt_library")
    op.drop_table("content_heroes")
```

- [ ] **Step 6: Проверить, что модели импортируются и миграция парсится**

Run: `.venv/bin/python -c "import backend.db.models; import importlib.util, pathlib; importlib.util.spec_from_file_location('m', 'alembic/versions/20260702_1200_content_factory_memory.py'); print('ok')"`
Expected: `ok` (без ImportError)

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260702_1200_content_factory_memory.py tests/test_factory_memory_models.py
git commit -m "feat(content-factory): 4 таблицы памяти (heroes/prompts/plan/feedback)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 4: Стейт и промпт Планёра

**Files:**
- Create: `backend/agents/content/factory/planner_state.py`
- Create: `backend/agents/content/factory/planner_prompts.py`
- Test: `tests/test_factory_planner.py` (только про промпт в этой задаче)

**Interfaces:**
- Produces:
  - `PlannerState(TypedDict)`: `niche: str`, `feedback_summary: str`, `topics: list[str]`, `plan_ids: list[str]`, `errors: list[str]`
  - `build_planner_prompt(niche: str, feedback_summary: str) -> str`
  - `PLANNER_SYSTEM_PROMPT: str`

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_planner.py
from backend.agents.content.factory.planner_prompts import (
    build_planner_prompt, PLANNER_SYSTEM_PROMPT,
)


def test_planner_prompt_mentions_niche_and_routines():
    p = build_planner_prompt("sto", feedback_summary="зашло: агент-напоминалка")
    assert "sto" in p
    assert "рутин" in p.lower()  # план по рутинам ниши
    assert "зашло: агент-напоминалка" in p  # фидбэк вплетён


def test_planner_prompt_empty_feedback_ok():
    p = build_planner_prompt("legal", feedback_summary="")
    assert "legal" in p
    assert isinstance(PLANNER_SYSTEM_PROMPT, str) and PLANNER_SYSTEM_PROMPT
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_planner.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.planner_prompts`

- [ ] **Step 3: Написать стейт и промпт**

```python
# backend/agents/content/factory/planner_state.py
"""Состояние графа Планёра контент-фабрики."""
from __future__ import annotations

from typing import TypedDict


class PlannerState(TypedDict):
    niche: str                 # вход: ниша/тема
    feedback_summary: str      # что заходило (из content_feedback)
    topics: list[str]          # сгенерированные темы-рутины
    plan_ids: list[str]        # id сохранённых записей content_plan
    errors: list[str]
```

```python
# backend/agents/content/factory/planner_prompts.py
"""Промпт Планёра: раскладывает нишу на список роликов по рутинам.

Адаптивен под любую нишу (параметр). Учитывает петлю обучения: во вход
подаётся feedback_summary — что уже заходило в этой нише.
"""
from __future__ import annotations

PLANNER_SYSTEM_PROMPT = (
    "Ты контент-стратег AI Digital Service. Твоя задача — разложить нишу "
    "на список коротких видео-роликов (Reels), каждый про ОДНУ рутину "
    "бизнеса, которую снимает AI-агент. Правило: сколько рутин в нише, "
    "столько роликов. Пиши конкретные рабочие рутины, не абстракции. "
    "Верни нумерованный список тем, по одной на строку, без вступления."
)


def build_planner_prompt(niche: str, feedback_summary: str) -> str:
    """Собирает user-промпт для генерации плана недели.

    Args:
        niche: ниша/тема (например ``"sto"``).
        feedback_summary: краткая сводка удачных тем из content_feedback
            (пустая строка — если истории ещё нет).

    Returns:
        Готовый user-промпт для llm_router.acomplete.
    """
    feedback_block = (
        f"\nЧто уже заходило в этой нише (планируй похожее по духу): {feedback_summary}"
        if feedback_summary.strip()
        else ""
    )
    return (
        f"Ниша: {niche}.\n"
        f"Составь план роликов: перечисли ключевые рутины этой ниши, "
        f"которые может автоматизировать AI-агент (напоминания, учёт остатков, "
        f"генерация документов, акты, ответы клиентам и т.п.).{feedback_block}\n"
        f"Каждая рутина = один ролик. Верни нумерованный список тем."
    )
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_planner.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/planner_state.py backend/agents/content/factory/planner_prompts.py tests/test_factory_planner.py
git commit -m "feat(content-factory): стейт и промпт Планёра (план по рутинам ниши)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 5: Узлы Планёра (plan_week, persist_plan)

**Files:**
- Create: `backend/agents/content/factory/planner_nodes.py`
- Test: `tests/test_factory_planner.py` (добавить блок узлов)

**Interfaces:**
- Consumes: `PlannerState`, `build_planner_prompt`, `PLANNER_SYSTEM_PROMPT`, `ContentPlan`, `ContentFeedback`.
- Produces:
  - `async def plan_week_node(state, *, router) -> dict` — заполняет `topics`. Фатально при падении LLM (raise_on_exhausted=True — паттерн `generate_text_node`).
  - `def load_feedback_node(state, *, session_factory) -> dict` — заполняет `feedback_summary` из `content_feedback` (verdict='зашло'); graceful при ошибке БД → пустая сводка.
  - `def persist_plan_node(state, *, session_factory) -> dict` — пишет `topics` в `content_plan` (status='planned'), заполняет `plan_ids`.
  - `_parse_topics(raw: str) -> list[str]` — парсит нумерованный список из ответа LLM.

- [ ] **Step 1: Write the failing test (добавить в tests/test_factory_planner.py)**

```python
# --- узлы Планёра ---
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import planner_nodes as pn


def _factory_rows(rows):
    """Фабрика сессии: execute().scalars().all() → rows; add/commit — заглушки."""
    def _f():
        s = MagicMock()
        s.execute.return_value.scalars.return_value.all.return_value = rows
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def _pstate(**over):
    base = dict(niche="sto", feedback_summary="", topics=[], plan_ids=[], errors=[])
    base.update(over)
    return base


def test_parse_topics_numbered_list():
    raw = "1. Напоминание о ТО\n2. Учёт остатков\n3. Генерация актов"
    assert pn._parse_topics(raw) == [
        "Напоминание о ТО", "Учёт остатков", "Генерация актов"]


def test_plan_week_fills_topics():
    router = AsyncMock()
    router.acomplete.return_value = "1. Напоминание о ТО\n2. Учёт остатков"
    out = asyncio.run(pn.plan_week_node(_pstate(), router=router))
    assert out["topics"] == ["Напоминание о ТО", "Учёт остатков"]


def test_plan_week_fatal_on_llm_failure():
    from backend.core.llm_router import LLMChainExhaustedError
    router = AsyncMock()
    router.acomplete.side_effect = LLMChainExhaustedError(
        task_type="content", last_error="down")
    import pytest
    with pytest.raises(LLMChainExhaustedError):
        asyncio.run(pn.plan_week_node(_pstate(), router=router))


def test_load_feedback_graceful_on_db_error():
    def _boom():
        raise RuntimeError("db down")
    out = pn.load_feedback_node(_pstate(), session_factory=_boom)
    assert out["feedback_summary"] == ""  # graceful


def test_persist_plan_writes_rows_and_returns_ids():
    out = pn.persist_plan_node(
        _pstate(topics=["A", "B"]), session_factory=_factory_rows([]))
    assert len(out["plan_ids"]) == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_planner.py -v -k "topics or plan_week or feedback or persist"`
Expected: FAIL — `ModuleNotFoundError: ...factory.planner_nodes`

- [ ] **Step 3: Написать узлы**

```python
# backend/agents/content/factory/planner_nodes.py
"""Узлы графа Планёра: load_feedback → plan_week → persist_plan.

plan_week фатален при падении LLM (план — ядро). load_feedback graceful
(нет истории → пустая сводка). persist_plan пишет темы в content_plan.
"""
from __future__ import annotations

import re
import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.planner_prompts import (
    PLANNER_SYSTEM_PROMPT, build_planner_prompt,
)
from backend.agents.content.factory.planner_state import PlannerState
from backend.db.models import ContentFeedback, ContentPlan
from backend.db.session import get_session


def _parse_topics(raw: str) -> list[str]:
    """Парсит нумерованный список тем из ответа LLM.

    Args:
        raw: сырой текст ответа (нумерованные строки).

    Returns:
        Список тем без нумерации и пустых строк.
    """
    topics: list[str] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        line = re.sub(r"^\s*\d+[\.\)]\s*", "", line)  # "1. " / "2) "
        line = line.lstrip("-•* ").strip()
        if line:
            topics.append(line)
    return topics


def load_feedback_node(state: PlannerState, *, session_factory=get_session) -> dict:
    """Собирает сводку удачных тем ниши из content_feedback. Graceful."""
    try:
        with session_factory() as s:
            rows = s.execute(
                select(ContentFeedback.topic)
                .where(ContentFeedback.niche == state["niche"])
                .where(ContentFeedback.verdict == "зашло")
            ).scalars().all()
        summary = ", ".join(rows)
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("planner load_feedback failed: {}", e)
        summary = ""
    return {"feedback_summary": summary}


async def plan_week_node(state: PlannerState, *, router) -> dict:
    """Генерит темы-рутины ниши. ФАТАЛЬНО при падении LLM (план — ядро)."""
    prompt = build_planner_prompt(state["niche"], state["feedback_summary"])
    raw = await router.acomplete(
        prompt=prompt, system_prompt=PLANNER_SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    topics = _parse_topics(raw)
    logger.info("planner plan_week: niche={} topics={}", state["niche"], len(topics))
    return {"topics": topics}


def persist_plan_node(state: PlannerState, *, session_factory=get_session) -> dict:
    """Пишет темы в content_plan (status=planned), возвращает plan_ids."""
    ids: list[str] = []
    with session_factory() as s:
        for topic in state["topics"]:
            row = ContentPlan(niche=state["niche"], topic=topic, status="planned")
            row.id = uuid.uuid4()
            s.add(row)
            ids.append(str(row.id))
        s.commit()
    logger.info("planner persist_plan: saved {} topics", len(ids))
    return {"plan_ids": ids}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_planner.py -v`
Expected: PASS (все, включая Task 4 промпт-тесты)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/planner_nodes.py tests/test_factory_planner.py
git commit -m "feat(content-factory): узлы Планёра (feedback→plan_week→persist)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 6: Сборка графа Планёра + run()

**Files:**
- Create: `backend/agents/content/factory/planner_graph.py`
- Test: `tests/test_factory_planner.py` (добавить тест сборки/прогона графа)

**Interfaces:**
- Consumes: `PlannerState`, `load_feedback_node`, `plan_week_node`, `persist_plan_node`.
- Produces: `async def run(*, niche: str, router=None, session_factory=None) -> dict` — прогоняет граф, возвращает финальный `PlannerState` как dict (с `plan_ids`).

- [ ] **Step 1: Write the failing test (добавить в tests/test_factory_planner.py)**

```python
# --- сборка графа Планёра ---
from backend.agents.content.factory import planner_graph


def test_planner_run_end_to_end():
    router = AsyncMock()
    router.acomplete.return_value = "1. Напоминание о ТО\n2. Учёт остатков"
    out = asyncio.run(planner_graph.run(
        niche="sto", router=router, session_factory=_factory_rows([])))
    assert out["niche"] == "sto"
    assert out["topics"] == ["Напоминание о ТО", "Учёт остатков"]
    assert len(out["plan_ids"]) == 2
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_planner.py::test_planner_run_end_to_end -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.planner_graph`

- [ ] **Step 3: Собрать граф**

```python
# backend/agents/content/factory/planner_graph.py
"""Граф Планёра (Граф A): load_feedback → plan_week → persist_plan.

Зависимости инъектируются через functools.partial (паттерн content/graph.py).
router/session_factory подменяемы в тестах.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import planner_nodes as nodes
from backend.agents.content.factory.planner_state import PlannerState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф Планёра из 3 узлов.

    Args:
        router: LLM-роутер для plan_week.
        session_factory: фабрика синхронной сессии для load_feedback/persist_plan.

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(PlannerState)
    g.add_node("load_feedback", partial(nodes.load_feedback_node, session_factory=session_factory))
    g.add_node("plan_week", partial(nodes.plan_week_node, router=router))
    g.add_node("persist_plan", partial(nodes.persist_plan_node, session_factory=session_factory))
    g.set_entry_point("load_feedback")
    g.add_edge("load_feedback", "plan_week")
    g.add_edge("plan_week", "persist_plan")
    g.add_edge("persist_plan", END)
    return g.compile()


async def run(*, niche: str, router=None, session_factory=None) -> dict:
    """Прогоняет граф Планёра один раз и возвращает финальный state.

    Args:
        niche: ниша/тема для планирования.
        router: LLM-роутер (None → дефолтный синглтон).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный PlannerState как dict (содержит plan_ids).
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: PlannerState = {
        "niche": niche, "feedback_summary": "",
        "topics": [], "plan_ids": [], "errors": [],
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_planner.py -v`
Expected: PASS (все тесты Планёра)

- [ ] **Step 5: Прогнать весь новый набор тестов фабрики**

Run: `.venv/bin/pytest tests/test_factory_schemas.py tests/test_factory_validation.py tests/test_factory_memory_models.py tests/test_factory_planner.py -v`
Expected: PASS (все)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/planner_graph.py tests/test_factory_planner.py
git commit -m "feat(content-factory): граф Планёра (Граф A) + run()

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Что НЕ входит в этот план (следующие планы)

- **Граф B (Производственная линия):** ensure_hero → direct_storyboard (Режиссёр) → engineer_prompts (Промпт-инженер) → generate_assets (Генератор) → assemble (Монтажёр). Использует схемы и валидатор из этого плана.
- **Петля обучения:** запись метрик в `content_feedback`, обновление `rating` в `prompt_library` по verdict.
- **UI/CLI:** утверждение плана, ручной ввод метрик, запуск производства.
- **Бэклог:** автосбор метрик с площадок.

Каждая из этих подсистем получит свой план после того, как фундамент встанет и будет проверен.
