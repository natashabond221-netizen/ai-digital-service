# Content Factory B1 — «Мозг» линии Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Построить под-граф B1 (load_topic → ensure_cast → direct_storyboard → engineer_prompts): тема плана → валидированная раскадровка с кастом ниши и готовыми provider-специфичными промптами, без единого вызова медиа-API.

**Architecture:** Каст ниши (2-4 персонажа) в `content_heroes`, переиспользуется. Режиссёр (LLM) генерит `VideoBrief` с validation-retry ×3. Промпт-инженер детерминированным шаблоном собирает provider-промпт (appearance персонажей сцены verbatim) + опциональный few-shot из `prompt_library`. Всё на моках. Паттерн узлов/графа — как в существующем Планёре (`planner_graph.py`/`planner_nodes.py`).

**Tech Stack:** Python 3.11, Pydantic v2, SQLAlchemy 2.0, LangGraph, pytest, loguru.

**Спека:** [docs/superpowers/specs/2026-07-02-content-factory-b1-brain-design.md](../specs/2026-07-02-content-factory-b1-brain-design.md)

## Global Constraints

- Type hinting + docstrings Google Style (правило CLAUDE.md).
- Файлы B1 живут под `backend/agents/content/factory/`.
- Ниша/провайдер — параметры, не хардкод.
- try-except вокруг всех БД/LLM; факт деградации пишется в `errors` (урок Task 5 фундамента).
- Логирование узлов через `loguru`.
- Async-узел с LLM: `router.acomplete(prompt=..., system_prompt=..., task_type="content", raise_on_exhausted=True)`; фатал при падении (паттерн `plan_week_node`).
- Sync-узлы БД: `with session_factory() as s:`; graceful где указано.
- id записей: `uuid.uuid4()` до commit (паттерн `persist_plan_node`).
- Тесты: async-узлы через `asyncio.run` + `AsyncMock`; sync-узлы БД — с фабрикой-моком (`MagicMock` c `__enter__`/`__exit__`).
- Обратная совместимость: правки схем/валидатора НЕ ломают тесты фундамента (test_factory_schemas, test_factory_validation, test_factory_memory_models, test_factory_planner).
- Миграция `20260702_1200` ещё НЕ в проде (БД локальная) — колонку `role` добавляем прямо в её `create_table("content_heroes")`, без новой ревизии.

---

## File Structure

- `schemas.py` (modify) — `HeroProfile.role`, `Scene.cast_in_scene`, `VideoBrief.cast`.
- `validation.py` (modify) — правило каста (роль сцены ∈ роли каста), сигнатура `known_roles=None`.
- `db/models.py` (modify) — `ContentHero.role`.
- `alembic/versions/20260702_1200_content_factory_memory.py` (modify) — колонка `role`.
- `production_state.py` (create) — `ProductionState`.
- `hero_prompts.py` (create) — промпт генерации каста.
- `director_prompts.py` (create) — промпт Режиссёра + сборка retry-фидбэка.
- `prompt_engineer.py` (create) — детерминированный сборщик provider-промпта + few-shot.
- `production_nodes.py` (create) — 4 узла.
- `production_graph.py` (create) — сборка B1-графа + `run()`.
- Тесты: `tests/test_factory_b1_schemas.py`, `tests/test_factory_b1_validation.py`, `tests/test_factory_prompt_engineer.py`, `tests/test_factory_production.py`.

---

## Task 1: Правки схем под каст (role, cast_in_scene, cast)

**Files:**
- Modify: `backend/agents/content/factory/schemas.py`
- Test: `tests/test_factory_b1_schemas.py`

**Interfaces:**
- Produces:
  - `HeroProfile(..., role: str = "")` — новое поле после voice_desc.
  - `Scene(..., cast_in_scene: list[str] = [])` — роли персонажей в кадре.
  - `VideoBrief(..., cast: list[HeroProfile] = [])` — труппа ролика (в дополнение к существующему `hero`, который НЕ трогаем ради обратной совместимости валидатора фундамента).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_b1_schemas.py
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _hero(role="мастер"):
    return HeroProfile(name="Иван", appearance="мужчина 40 лет в синей робе",
                       voice_desc="низкий", role=role)


def test_hero_has_role():
    assert _hero().role == "мастер"


def test_hero_role_defaults_empty():
    h = HeroProfile(name="X", appearance="y", voice_desc="z")
    assert h.role == ""


def test_scene_has_cast_in_scene():
    s = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
              duration_sec=2.0, cast_in_scene=["мастер", "клиент"])
    assert s.cast_in_scene == ["мастер", "клиент"]


def test_scene_cast_defaults_empty():
    s = Scene(index=0, visual_desc="v", motion="m", shot_type="общий", duration_sec=2.0)
    assert s.cast_in_scene == []


def test_videobrief_has_cast():
    brief = VideoBrief(niche="sto", topic="ТО", hero=_hero(),
                       world="сервис", style_preset="cinematic",
                       cast=[_hero("мастер"), _hero("клиент")])
    assert [h.role for h in brief.cast] == ["мастер", "клиент"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_b1_schemas.py -v`
Expected: FAIL — `HeroProfile` не принимает `role` / `Scene` не принимает `cast_in_scene`.

- [ ] **Step 3: Внести правки в schemas.py**

В `HeroProfile` добавить после `voice_desc: str`:
```python
    role: str = ""
```
Обновить docstring Attributes: добавить строку `role: роль в касте (мастер | приёмщик | клиент).`

В `Scene` добавить после `sfx: str | None = None` (перед continuity_from_prev):
```python
    cast_in_scene: list[str] = Field(default_factory=list)
```
Обновить docstring: `cast_in_scene: роли персонажей каста в кадре этой сцены.`

В `VideoBrief` добавить после `hero: HeroProfile`:
```python
    cast: list[HeroProfile] = Field(default_factory=list)
```
Обновить docstring: `cast: труппа ролика (2-4 персонажа); hero — главный/первый.`

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_b1_schemas.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Прогнать тесты фундамента — обратная совместимость**

Run: `.venv/bin/pytest tests/test_factory_schemas.py tests/test_factory_validation.py -v`
Expected: PASS (все прежние тесты зелёные — новые поля имеют дефолты, ничего не сломано)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/schemas.py tests/test_factory_b1_schemas.py
git commit -m "feat(content-factory): каст в схемах (role, cast_in_scene, cast)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 2: Правило каста в валидаторе

**Files:**
- Modify: `backend/agents/content/factory/validation.py`
- Test: `tests/test_factory_b1_validation.py`

**Interfaces:**
- Consumes: `VideoBrief`, `Scene` с `cast_in_scene` из Task 1.
- Produces: `validate_brief(brief: VideoBrief, known_roles: set[str] | None = None) -> list[str]` — при переданном `known_roles` добавляет правило: каждая роль в `scene.cast_in_scene` ∈ known_roles. Без `known_roles` — поведение как раньше (обратная совместимость).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_b1_validation.py
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.validation import validate_brief


def _hero(role):
    return HeroProfile(name=role, appearance="мужчина 40 лет в синей робе, борода",
                       voice_desc="низкий", role=role)


def _scene(index, cast, **over):
    base = dict(index=index, visual_desc="v", motion="m", shot_type="общий",
                duration_sec=2.0, cast_in_scene=cast, last_frame_desc="конец")
    base.update(over)
    return Scene(**base)


def _brief(scenes, cast):
    return VideoBrief(niche="sto", topic="ТО", hero=cast[0], world="сервис",
                      style_preset="cinematic", cast=cast, scenes=scenes)


def test_cast_role_in_known_roles_passes():
    cast = [_hero("мастер"), _hero("клиент")]
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["мастер", "клиент"])], cast)
    assert validate_brief(b, known_roles={"мастер", "клиент"}) == []


def test_unknown_role_is_error():
    cast = [_hero("мастер")]
    b = _brief([_scene(0, ["приёмщик"])], cast)
    errs = validate_brief(b, known_roles={"мастер"})
    assert any("приёмщик" in e for e in errs)


def test_without_known_roles_cast_rule_inactive():
    cast = [_hero("мастер")]
    b = _brief([_scene(0, ["ктоугодно"])], cast)
    # без known_roles правило каста не активно — ошибок про роль нет
    assert not any("роль" in e.lower() for e in validate_brief(b))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_b1_validation.py -v`
Expected: FAIL — `validate_brief() got unexpected keyword argument 'known_roles'`

- [ ] **Step 3: Расширить validate_brief**

Изменить сигнатуру и добавить правило в конец (перед `return errors`):
```python
def validate_brief(brief: VideoBrief, known_roles: set[str] | None = None) -> list[str]:
```
Обновить docstring Args: `known_roles: множество валидных ролей каста; если передано — каждая роль сцены обязана в нём быть.`

Перед `return errors` вставить:
```python
    if known_roles is not None:
        for pos, sc in enumerate(scenes):
            for role in sc.cast_in_scene:
                if role not in known_roles:
                    errors.append(f"сцена {pos}: роль '{role}' отсутствует в касте ролика")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_b1_validation.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Обратная совместимость**

Run: `.venv/bin/pytest tests/test_factory_validation.py -v`
Expected: PASS (все прежние — сигнатура с дефолтом known_roles=None, старые вызовы работают)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/validation.py tests/test_factory_b1_validation.py
git commit -m "feat(content-factory): правило каста в валидаторе (роль сцены в касте)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 3: Колонка role в content_heroes

**Files:**
- Modify: `backend/db/models.py` (класс `ContentHero`)
- Modify: `alembic/versions/20260702_1200_content_factory_memory.py`
- Test: `tests/test_factory_memory_models.py` (дополнить)

**Interfaces:**
- Produces: `ContentHero.role` (String(64), nullable=False, server_default="").

- [ ] **Step 1: Write the failing test (дополнить существующий файл)**

Добавить в `tests/test_factory_memory_models.py` в конец функции `test_content_hero_columns` (или отдельным тестом):
```python
def test_content_hero_has_role_column():
    from backend.db.models import ContentHero
    assert "role" in ContentHero.__table__.columns.keys()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_memory_models.py::test_content_hero_has_role_column -v`
Expected: FAIL — колонки `role` нет.

- [ ] **Step 3: Добавить role в модель**

В `backend/db/models.py`, класс `ContentHero`, после `voice_desc`:
```python
    role: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")
```

- [ ] **Step 4: Добавить role в миграцию**

В `alembic/versions/20260702_1200_content_factory_memory.py`, в `create_table("content_heroes")`, после колонки `voice_desc`:
```python
        sa.Column("role", sa.String(64), nullable=False, server_default=""),
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_memory_models.py -v`
Expected: PASS (все, включая новый)

- [ ] **Step 6: Проверить импорт моделей и парсинг миграции**

Run: `.venv/bin/python -c "import backend.db.models; print('ok')"`
Expected: `ok`

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260702_1200_content_factory_memory.py tests/test_factory_memory_models.py
git commit -m "feat(content-factory): колонка role в content_heroes

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 4: ProductionState + промпты (каст, режиссёр)

**Files:**
- Create: `backend/agents/content/factory/production_state.py`
- Create: `backend/agents/content/factory/hero_prompts.py`
- Create: `backend/agents/content/factory/director_prompts.py`
- Test: `tests/test_factory_production.py` (только промпты в этой задаче)

**Interfaces:**
- Produces:
  - `ProductionState(TypedDict)`: `niche, topic, provider, forced_topic, plan_id, subtitles_enabled, cast, brief, scene_prompts, validation_attempts, errors`.
  - `CAST_SYSTEM_PROMPT: str`, `build_cast_prompt(niche: str) -> str`.
  - `DIRECTOR_SYSTEM_PROMPT: str`, `build_director_prompt(niche, topic, cast, subtitles_enabled) -> str`, `build_retry_feedback(errors: list[str]) -> str`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_production.py
from backend.agents.content.factory.hero_prompts import build_cast_prompt, CAST_SYSTEM_PROMPT
from backend.agents.content.factory.director_prompts import (
    build_director_prompt, build_retry_feedback, DIRECTOR_SYSTEM_PROMPT,
)
from backend.agents.content.factory.schemas import HeroProfile


def _cast():
    return [HeroProfile(name="Иван", appearance="мужчина 40, синяя роба",
                        voice_desc="низкий", role="мастер"),
            HeroProfile(name="Пётр", appearance="парень 25, футболка",
                        voice_desc="звонкий", role="клиент")]


def test_cast_prompt_mentions_niche_and_count():
    p = build_cast_prompt("sto")
    assert "sto" in p
    assert "2" in p and "4" in p  # труппа 2-4 персонажа
    assert isinstance(CAST_SYSTEM_PROMPT, str) and CAST_SYSTEM_PROMPT


def test_director_prompt_lists_cast_roles():
    p = build_director_prompt("sto", "агент-напоминалка", _cast(), subtitles_enabled=True)
    assert "мастер" in p and "клиент" in p
    assert "агент-напоминалка" in p
    assert isinstance(DIRECTOR_SYSTEM_PROMPT, str) and DIRECTOR_SYSTEM_PROMPT


def test_retry_feedback_includes_errors():
    fb = build_retry_feedback(["сцена 0: роль 'приёмщик' отсутствует в касте"])
    assert "приёмщик" in fb
    assert "исправ" in fb.lower()  # инструкция исправить
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_production.py -v`
Expected: FAIL — модули не найдены.

- [ ] **Step 3: Создать production_state.py**

```python
# backend/agents/content/factory/production_state.py
"""Состояние графа B1 (мозг производственной линии)."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.schemas import HeroProfile, VideoBrief


class ProductionState(TypedDict):
    # вход
    niche: str
    topic: str
    provider: str                    # grok | kling | nano-banana
    forced_topic: str | None
    plan_id: str | None
    subtitles_enabled: bool
    # наработано
    cast: list[HeroProfile]
    brief: VideoBrief | None
    scene_prompts: list[dict]
    validation_attempts: int
    errors: list[str]
```

- [ ] **Step 4: Создать hero_prompts.py**

```python
# backend/agents/content/factory/hero_prompts.py
"""Промпт генерации каста ниши (труппа 2-4 персонажа с ролями)."""
from __future__ import annotations

CAST_SYSTEM_PROMPT = (
    "Ты кастинг-директор для короткого видео о бизнесе. Придумай труппу "
    "персонажей для ниши: живых, узнаваемых людей с профессиональными ролями. "
    "У каждого — имя, роль, толстое описание внешности (50-80 слов: возраст, "
    "телосложение, одежда, черты лица) и тембр голоса. Верни JSON-массив "
    "объектов с ключами name, role, appearance, voice_desc."
)


def build_cast_prompt(niche: str) -> str:
    """Собирает user-промпт для генерации каста ниши.

    Args:
        niche: ниша (например ``"sto"``).

    Returns:
        User-промпт для llm_router.acomplete.
    """
    return (
        f"Ниша: {niche}.\n"
        f"Создай труппу из 2-4 персонажей, которые естественно появляются в "
        f"роликах этой ниши (например: мастер, приёмщик, клиент). Каждый — с "
        f"уникальной внешностью для консистентности между роликами."
    )
```

- [ ] **Step 5: Создать director_prompts.py**

```python
# backend/agents/content/factory/director_prompts.py
"""Промпт Режиссёра: раскадровка VideoBrief + сборка retry-фидбэка валидатора."""
from __future__ import annotations

from backend.agents.content.factory.schemas import HeroProfile

DIRECTOR_SYSTEM_PROMPT = (
    "Ты видео-режиссёр коротких вертикальных роликов (Reels) о пользе "
    "AI-агентов для бизнеса. Строишь раскадровку из 4-6 сцен по ~2-3 секунды. "
    "Правила непрерывности: если между сценами есть движение или перемещение "
    "(персонаж входит, объект едет), ставь continuity_from_prev=true и опиши "
    "last_frame_desc предыдущей сцены. В каждой сцене укажи cast_in_scene — "
    "роли персонажей в кадре (только из данной труппы). Верни JSON VideoBrief "
    "с ключами world, style_preset, scenes[]."
)


def build_director_prompt(
    niche: str, topic: str, cast: list[HeroProfile], subtitles_enabled: bool,
) -> str:
    """Собирает user-промпт Режиссёра.

    Args:
        niche: ниша.
        topic: тема/рутина ролика.
        cast: труппа (роли доступны Режиссёру для назначения в сцены).
        subtitles_enabled: нужны ли субтитры (влияет на заполнение subtitle_ru).

    Returns:
        User-промпт для llm_router.acomplete.
    """
    roster = "; ".join(f"{h.role} ({h.name}): {h.appearance}" for h in cast)
    subs = "Заполни subtitle_ru для реплик." if subtitles_enabled else "Субтитры не нужны."
    return (
        f"Ниша: {niche}. Тема ролика: {topic}.\n"
        f"Труппа (используй только эти роли в cast_in_scene): {roster}.\n"
        f"{subs}\n"
        f"Построй раскадровку 4-6 сцен, показывающую, как AI-агент снимает эту "
        f"рутину бизнеса. Соблюдай непрерывность сцен."
    )


def build_retry_feedback(errors: list[str]) -> str:
    """Собирает фидбэк для повторной генерации после провала валидации.

    Args:
        errors: список ошибок от validate_brief.

    Returns:
        Текст с перечнем ошибок и инструкцией исправить.
    """
    bullets = "\n".join(f"- {e}" for e in errors)
    return (
        f"Твой прошлый бриф не прошёл проверку. Ошибки:\n{bullets}\n"
        f"Исправь их и верни корректный JSON VideoBrief."
    )
```

- [ ] **Step 6: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_production.py -v`
Expected: PASS (3 passed)

- [ ] **Step 7: Commit**

```bash
git add backend/agents/content/factory/production_state.py backend/agents/content/factory/hero_prompts.py backend/agents/content/factory/director_prompts.py tests/test_factory_production.py
git commit -m "feat(content-factory): ProductionState + промпты каста и Режиссёра

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 5: Промпт-инженер (детерминированный сборщик)

**Files:**
- Create: `backend/agents/content/factory/prompt_engineer.py`
- Test: `tests/test_factory_prompt_engineer.py`

**Interfaces:**
- Consumes: `VideoBrief`, `Scene`, `HeroProfile` (с role/cast_in_scene).
- Produces:
  - `build_scene_prompt(brief: VideoBrief, scene: Scene, provider: str, few_shot: list[str] | None = None) -> str` — толстый provider-промпт: world + appearance персонажей из cast_in_scene (verbatim) + visual_desc + motion + shot_type + continuity-хвост (если continuity_from_prev).
  - `engineer_all(brief: VideoBrief, provider: str, few_shot: list[str] | None = None) -> list[dict]` — список `{index, provider_prompt, is_continuity, cast}` по всем сценам.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_factory_prompt_engineer.py
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.prompt_engineer import build_scene_prompt, engineer_all


def _cast():
    return [HeroProfile(name="Иван", appearance="МАСТЕР_ВНЕШНОСТЬ_МАРКЕР",
                        voice_desc="низкий", role="мастер"),
            HeroProfile(name="Пётр", appearance="КЛИЕНТ_ВНЕШНОСТЬ_МАРКЕР",
                        voice_desc="звонкий", role="клиент")]


def _brief(scenes):
    cast = _cast()
    return VideoBrief(niche="sto", topic="ТО", hero=cast[0],
                      world="WORLD_МАРКЕР сервис", style_preset="cinematic",
                      cast=cast, scenes=scenes)


def _scene(index, cast, cont=False, **over):
    base = dict(index=index, visual_desc="машина в боксе", motion="проезд",
                shot_type="общий", duration_sec=2.0, cast_in_scene=cast,
                continuity_from_prev=cont, last_frame_desc="машина у ворот")
    base.update(over)
    return Scene(**base)


def test_prompt_includes_world_and_only_scene_cast_appearance():
    b = _brief([_scene(0, ["мастер"])])
    p = build_scene_prompt(b, b.scenes[0], provider="grok")
    assert "WORLD_МАРКЕР" in p
    assert "МАСТЕР_ВНЕШНОСТЬ_МАРКЕР" in p       # мастер в сцене → его внешность есть
    assert "КЛИЕНТ_ВНЕШНОСТЬ_МАРКЕР" not in p   # клиента в сцене нет → его внешности нет


def test_continuity_tail_only_when_flag():
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["мастер"], cont=True)])
    p0 = build_scene_prompt(b, b.scenes[0], provider="grok")
    p1 = build_scene_prompt(b, b.scenes[1], provider="grok")
    assert "продолжается" not in p0.lower()      # у первой continuity нет
    assert "продолжается" in p1.lower()           # у второй — есть хвост


def test_few_shot_included_when_provided():
    b = _brief([_scene(0, ["мастер"])])
    p = build_scene_prompt(b, b.scenes[0], provider="grok",
                           few_shot=["ПРИМЕР_ПРОМПТА_МАРКЕР"])
    assert "ПРИМЕР_ПРОМПТА_МАРКЕР" in p


def test_engineer_all_returns_dicts_per_scene():
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["клиент"], cont=True)])
    out = engineer_all(b, provider="grok")
    assert len(out) == 2
    assert out[0]["index"] == 0 and out[0]["is_continuity"] is False
    assert out[1]["is_continuity"] is True
    assert out[0]["provider_prompt"]  # непустой
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_prompt_engineer.py -v`
Expected: FAIL — модуль не найден.

- [ ] **Step 3: Создать prompt_engineer.py**

```python
# backend/agents/content/factory/prompt_engineer.py
"""Детерминированный сборщик provider-специфичного промпта сцены.

Толстый self-contained промпт (паттерн KupkaProd): world + appearance
персонажей сцены verbatim + визуал + движение + план. Continuity-хвост —
только где continuity_from_prev. Few-shot из prompt_library — опционально.
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import Scene, VideoBrief


def _scene_cast_appearances(brief: VideoBrief, scene: Scene) -> list[str]:
    """Возвращает appearance персонажей, чьи роли есть в cast_in_scene сцены.

    Args:
        brief: бриф ролика (в нём каст).
        scene: сцена с ролями cast_in_scene.

    Returns:
        Список строк appearance (только для персонажей этой сцены).
    """
    by_role = {h.role: h for h in brief.cast}
    out: list[str] = []
    for role in scene.cast_in_scene:
        hero = by_role.get(role)
        if hero:
            out.append(f"{role} ({hero.name}): {hero.appearance}")
    return out


def build_scene_prompt(
    brief: VideoBrief, scene: Scene, provider: str,
    few_shot: list[str] | None = None,
) -> str:
    """Собирает provider-специфичный промпт одной сцены.

    Args:
        brief: бриф ролика (world, cast).
        scene: сцена.
        provider: целевой провайдер (grok | kling | nano-banana).
        few_shot: опциональные примеры проверенных промптов из prompt_library.

    Returns:
        Готовый текстовый промпт для видео/картиночной модели.
    """
    parts: list[str] = [f"[{provider}] Сцена {scene.index}."]
    parts.append(f"Мир: {brief.world}. Стиль: {brief.style_preset}.")
    for app in _scene_cast_appearances(brief, scene):
        parts.append(f"Персонаж — {app}")
    parts.append(f"В кадре: {scene.visual_desc}. Движение: {scene.motion}. "
                 f"План: {scene.shot_type}.")
    if scene.continuity_from_prev:
        parts.append(f"Кадр продолжается от предыдущей сцены "
                     f"(последний кадр: {brief.scenes[scene.index - 1].last_frame_desc}).")
    if few_shot:
        parts.append("Образцы удачных промптов:\n" + "\n".join(few_shot))
    return "\n".join(parts)


def engineer_all(
    brief: VideoBrief, provider: str, few_shot: list[str] | None = None,
) -> list[dict]:
    """Собирает промпты для всех сцен брифа.

    Args:
        brief: бриф ролика.
        provider: целевой провайдер.
        few_shot: опциональные few-shot примеры.

    Returns:
        Список dict по сценам: index, provider_prompt, is_continuity, cast.
    """
    result: list[dict] = []
    for sc in brief.scenes:
        result.append({
            "index": sc.index,
            "provider_prompt": build_scene_prompt(brief, sc, provider, few_shot),
            "is_continuity": sc.continuity_from_prev,
            "cast": list(sc.cast_in_scene),
        })
    return result
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_prompt_engineer.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/prompt_engineer.py tests/test_factory_prompt_engineer.py
git commit -m "feat(content-factory): промпт-инженер (толстый provider-промпт сцены)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 6: Узлы B1 (load_topic, ensure_cast, direct_storyboard, engineer_prompts)

**Files:**
- Create: `backend/agents/content/factory/production_nodes.py`
- Test: `tests/test_factory_production.py` (дополнить блоком узлов)

**Interfaces:**
- Consumes: `ProductionState`, промпты (Task 4), `build_scene_prompt`/`engineer_all` (Task 5), валидатор (Task 2), модели `ContentPlan`/`ContentHero`, `_parse_json_cast`/`_parse_json_brief` (хелперы парсинга LLM-ответа — определены в этой задаче).
- Produces:
  - `def load_topic_node(state, *, session_factory) -> dict` — тема из forced_topic или content_plan (planned→in_production); фатал если темы нет.
  - `async def ensure_cast_node(state, *, router, session_factory) -> dict` — каст из content_heroes или генерация; фатал при провале.
  - `async def direct_storyboard_node(state, *, router) -> dict` — Режиссёр с validation-retry ×3; фатал после 3.
  - `def engineer_prompts_node(state, *, session_factory) -> dict` — few-shot из prompt_library (graceful) + engineer_all.
  - `MAX_DIRECTOR_RETRIES = 3`.

- [ ] **Step 1: Write the failing test (дополнить tests/test_factory_production.py)**

```python
# --- узлы B1 ---
import asyncio, json
import pytest
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import production_nodes as pn
from backend.agents.content.factory.schemas import HeroProfile


def _factory(rows=None, count=None):
    def _f():
        s = MagicMock()
        if rows is not None:
            s.execute.return_value.scalars.return_value.all.return_value = rows
        if count is not None:
            s.execute.return_value.scalar.return_value = count
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def _pstate(**over):
    base = dict(niche="sto", topic="", provider="grok", forced_topic="агент-напоминалка",
                plan_id=None, subtitles_enabled=False, cast=[], brief=None,
                scene_prompts=[], validation_attempts=0, errors=[])
    base.update(over)
    return base


def _cast_json():
    return json.dumps([
        {"name": "Иван", "role": "мастер", "appearance": "мужчина 40 лет, синяя роба, борода", "voice_desc": "низкий"},
        {"name": "Пётр", "role": "клиент", "appearance": "парень 25 лет, футболка, улыбка", "voice_desc": "звонкий"},
    ])


def _brief_json(bad=False):
    idx = 5 if bad else 1   # bad → разрыв index (невалидно)
    return json.dumps({
        "world": "автосервис, тёплый свет", "style_preset": "cinematic",
        "scenes": [
            {"index": 0, "visual_desc": "мастер у машины", "motion": "проезд",
             "shot_type": "общий", "duration_sec": 2.5, "cast_in_scene": ["мастер"],
             "continuity_from_prev": False, "last_frame_desc": "мастер берёт планшет"},
            {"index": idx, "visual_desc": "клиент кивает", "motion": "крупный",
             "shot_type": "крупный", "duration_sec": 2.0, "cast_in_scene": ["клиент"],
             "continuity_from_prev": False, "last_frame_desc": ""},
        ],
    })


def test_load_topic_uses_forced():
    out = pn.load_topic_node(_pstate(forced_topic="моя тема"), session_factory=_factory())
    assert out["topic"] == "моя тема"


def test_load_topic_fatal_without_topic():
    with pytest.raises(Exception):
        pn.load_topic_node(_pstate(forced_topic=None), session_factory=_factory(rows=[]))


def test_ensure_cast_reuses_existing():
    existing = [HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")]
    router = AsyncMock()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=existing)))
    assert [h.role for h in out["cast"]] == ["мастер"]
    router.acomplete.assert_not_called()   # каст есть → LLM не зовётся


def test_ensure_cast_generates_when_empty():
    router = AsyncMock(); router.acomplete.return_value = _cast_json()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=[])))
    assert [h.role for h in out["cast"]] == ["мастер", "клиент"]


def test_director_retries_then_succeeds():
    router = AsyncMock()
    router.acomplete.side_effect = [_brief_json(bad=True), _brief_json(bad=False)]
    st = _pstate(cast=[
        HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер"),
        HeroProfile(name="П", appearance="b"*25, voice_desc="v", role="клиент")])
    out = asyncio.run(pn.direct_storyboard_node(st, router=router))
    assert out["brief"] is not None
    assert out["validation_attempts"] == 2      # со 2-й попытки прошло
    assert router.acomplete.call_count == 2


def test_director_fatal_after_3():
    router = AsyncMock(); router.acomplete.return_value = _brief_json(bad=True)
    st = _pstate(cast=[HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")])
    with pytest.raises(Exception):
        asyncio.run(pn.direct_storyboard_node(st, router=router))
    assert router.acomplete.call_count == pn.MAX_DIRECTOR_RETRIES


def test_engineer_prompts_builds_from_brief():
    from backend.agents.content.factory.schemas import Scene, VideoBrief
    cast = [HeroProfile(name="И", appearance="МАРКЕР"*3, voice_desc="v", role="мастер")]
    brief = VideoBrief(niche="sto", topic="ТО", hero=cast[0], world="W",
                       style_preset="cinematic", cast=cast,
                       scenes=[Scene(index=0, visual_desc="v", motion="m",
                               shot_type="общий", duration_sec=2.0, cast_in_scene=["мастер"])])
    # prompt_library пустая → few-shot не подмешивается, но узел не падает
    out = pn.engineer_prompts_node(_pstate(brief=brief), session_factory=_factory(rows=[]))
    assert len(out["scene_prompts"]) == 1
    assert out["scene_prompts"][0]["provider_prompt"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_production.py -v -k "load_topic or ensure_cast or director or engineer_prompts"`
Expected: FAIL — модуль `production_nodes` не найден.

- [ ] **Step 3: Создать production_nodes.py**

```python
# backend/agents/content/factory/production_nodes.py
"""Узлы графа B1: load_topic → ensure_cast → direct_storyboard → engineer_prompts.

Режиссёр — validation-retry ×3 → фатал (бриф ядро). Каст и тема обязательны.
prompt_library — graceful (few-shot опционален). Обсервабельность: факт
деградации пишется в errors (урок Task 5 фундамента).
"""
from __future__ import annotations

import json
import uuid

from loguru import logger
from sqlalchemy import func, select

from backend.agents.content.factory.director_prompts import (
    DIRECTOR_SYSTEM_PROMPT, build_director_prompt, build_retry_feedback,
)
from backend.agents.content.factory.hero_prompts import (
    CAST_SYSTEM_PROMPT, build_cast_prompt,
)
from backend.agents.content.factory.prompt_engineer import engineer_all
from backend.agents.content.factory.production_state import ProductionState
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.validation import validate_brief
from backend.db.models import ContentHero, ContentPlan, PromptLibrary
from backend.db.session import get_session

MAX_DIRECTOR_RETRIES = 3


def _strip_json(raw: str) -> str:
    """Убирает markdown-обёртку ```json ... ``` из ответа LLM."""
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("```", 2)[1] if "```" in raw[3:] else raw[3:]
        if raw.startswith("json"):
            raw = raw[4:]
    return raw.strip("` \n")


def load_topic_node(state: ProductionState, *, session_factory=get_session) -> dict:
    """Берёт тему: forced_topic или content_plan(planned→in_production). Фатал без темы."""
    if state["forced_topic"]:
        return {"topic": state["forced_topic"]}
    with session_factory() as s:
        row = s.execute(
            select(ContentPlan)
            .where(ContentPlan.niche == state["niche"])
            .where(ContentPlan.status == "planned")
            .limit(1)
        ).scalars().all()
        if not row:
            raise ValueError(f"нет запланированных тем для ниши {state['niche']}")
        plan = row[0]
        plan.status = "in_production"
        s.commit()
        return {"topic": plan.topic, "plan_id": str(plan.id)}


async def ensure_cast_node(
    state: ProductionState, *, router, session_factory=get_session,
) -> dict:
    """Каст ниши из content_heroes или генерация LLM. Фатал при провале."""
    with session_factory() as s:
        rows = s.execute(
            select(ContentHero).where(ContentHero.niche == state["niche"])
        ).scalars().all()
    if rows:
        cast = [HeroProfile(name=r.name, appearance=r.appearance,
                            voice_desc=r.voice_desc, role=r.role) for r in rows]
        logger.info("ensure_cast: reuse {} heroes for {}", len(cast), state["niche"])
        return {"cast": cast}
    raw = await router.acomplete(
        prompt=build_cast_prompt(state["niche"]), system_prompt=CAST_SYSTEM_PROMPT,
        task_type="content", raise_on_exhausted=True,
    )
    data = json.loads(_strip_json(raw))
    cast = [HeroProfile(name=d["name"], appearance=d["appearance"],
                        voice_desc=d["voice_desc"], role=d["role"]) for d in data]
    with session_factory() as s:
        for h in cast:
            row = ContentHero(niche=state["niche"], name=h.name, appearance=h.appearance,
                              voice_desc=h.voice_desc, role=h.role)
            row.id = uuid.uuid4()
            s.add(row)
        s.commit()
    logger.info("ensure_cast: generated {} heroes for {}", len(cast), state["niche"])
    return {"cast": cast}


def _build_brief(state: ProductionState, raw: str) -> VideoBrief:
    """Парсит JSON-ответ Режиссёра в VideoBrief (каст и topic — из state)."""
    data = json.loads(_strip_json(raw))
    scenes = [Scene(**sc) for sc in data["scenes"]]
    return VideoBrief(
        niche=state["niche"], topic=state["topic"], hero=state["cast"][0],
        world=data["world"], style_preset=data["style_preset"],
        subtitles_enabled=state["subtitles_enabled"], cast=state["cast"], scenes=scenes,
    )


async def direct_storyboard_node(state: ProductionState, *, router) -> dict:
    """Режиссёр с validation-retry ×3. Фатал после MAX_DIRECTOR_RETRIES."""
    known_roles = {h.role for h in state["cast"]}
    prompt = build_director_prompt(
        state["niche"], state["topic"], state["cast"], state["subtitles_enabled"])
    last_errors: list[str] = []
    for attempt in range(1, MAX_DIRECTOR_RETRIES + 1):
        user_prompt = prompt
        if last_errors:
            user_prompt = prompt + "\n\n" + build_retry_feedback(last_errors)
        raw = await router.acomplete(
            prompt=user_prompt, system_prompt=DIRECTOR_SYSTEM_PROMPT,
            task_type="content", raise_on_exhausted=True,
        )
        try:
            brief = _build_brief(state, raw)
        except Exception as e:  # noqa: BLE001 — невалидный JSON/схема = ещё одна попытка
            last_errors = [f"невалидный VideoBrief: {e}"]
            logger.warning("director attempt {} parse failed: {}", attempt, e)
            continue
        errors = validate_brief(brief, known_roles=known_roles)
        if not errors:
            logger.info("director ok on attempt {}", attempt)
            return {"brief": brief, "validation_attempts": attempt}
        last_errors = errors
        logger.warning("director attempt {} invalid: {}", attempt, errors)
    raise ValueError(
        f"Режиссёр не выдал валидный бриф за {MAX_DIRECTOR_RETRIES} попыток: {last_errors}")


def engineer_prompts_node(
    state: ProductionState, *, session_factory=get_session,
) -> dict:
    """Собирает provider-промпты по всем сценам. few-shot из prompt_library graceful."""
    brief = state["brief"]
    few_shot: list[str] | None = None
    try:
        with session_factory() as s:
            rows = s.execute(
                select(PromptLibrary.prompt_template)
                .where(PromptLibrary.provider == state["provider"])
                .order_by(PromptLibrary.rating.desc())
                .limit(3)
            ).scalars().all()
        few_shot = list(rows) or None
    except Exception as e:  # noqa: BLE001 — few-shot опционален
        logger.warning("engineer_prompts few_shot skipped: {}", e)
        errors = list(state["errors"])
        errors.append(f"few_shot: {e}")
        prompts = engineer_all(brief, state["provider"], None)
        return {"scene_prompts": prompts, "errors": errors}
    prompts = engineer_all(brief, state["provider"], few_shot)
    logger.info("engineer_prompts: {} scenes, few_shot={}", len(prompts), bool(few_shot))
    return {"scene_prompts": prompts}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_production.py -v`
Expected: PASS (все — промпты Task 4 + узлы Task 6)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/production_nodes.py tests/test_factory_production.py
git commit -m "feat(content-factory): узлы B1 (load_topic/ensure_cast/director/engineer)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 7: Сборка графа B1 + run()

**Files:**
- Create: `backend/agents/content/factory/production_graph.py`
- Test: `tests/test_factory_production.py` (дополнить e2e-тестом)

**Interfaces:**
- Consumes: `ProductionState`, все 4 узла (Task 6).
- Produces: `async def run(*, niche, provider="grok", forced_topic=None, subtitles_enabled=False, router=None, session_factory=None) -> dict` — прогон B1, финальный state с `scene_prompts`.

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# --- сборка графа B1 ---
from backend.agents.content.factory import production_graph


def test_b1_run_end_to_end():
    router = AsyncMock()
    # ensure_cast (каст из БД, LLM не нужен) → director (валидный бриф)
    router.acomplete.return_value = _brief_json(bad=False)
    existing = [
        HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер"),
        HeroProfile(name="П", appearance="b"*25, voice_desc="v", role="клиент")]
    out = asyncio.run(production_graph.run(
        niche="sto", provider="grok", forced_topic="агент-напоминалка",
        router=router, session_factory=_factory(rows=existing)))
    assert out["topic"] == "агент-напоминалка"
    assert out["brief"] is not None
    assert len(out["scene_prompts"]) >= 1
    assert out["scene_prompts"][0]["provider_prompt"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_production.py::test_b1_run_end_to_end -v`
Expected: FAIL — модуль `production_graph` не найден.

- [ ] **Step 3: Создать production_graph.py**

```python
# backend/agents/content/factory/production_graph.py
"""Граф B1 (мозг линии): load_topic → ensure_cast → direct_storyboard → engineer_prompts.

Зависимости через functools.partial (паттерн planner_graph.py). Медиа НЕ
генерится — на выходе валидированный бриф + provider-промпты (это делает B2).
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import production_nodes as nodes
from backend.agents.content.factory.production_state import ProductionState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф B1 из 4 узлов.

    Args:
        router: LLM-роутер (ensure_cast, direct_storyboard).
        session_factory: фабрика сессии (load_topic, ensure_cast, engineer_prompts).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(ProductionState)
    g.add_node("load_topic", partial(nodes.load_topic_node, session_factory=session_factory))
    g.add_node("ensure_cast", partial(nodes.ensure_cast_node, router=router, session_factory=session_factory))
    g.add_node("direct_storyboard", partial(nodes.direct_storyboard_node, router=router))
    g.add_node("engineer_prompts", partial(nodes.engineer_prompts_node, session_factory=session_factory))
    g.set_entry_point("load_topic")
    g.add_edge("load_topic", "ensure_cast")
    g.add_edge("ensure_cast", "direct_storyboard")
    g.add_edge("direct_storyboard", "engineer_prompts")
    g.add_edge("engineer_prompts", END)
    return g.compile()


async def run(
    *, niche: str, provider: str = "grok", forced_topic: str | None = None,
    subtitles_enabled: bool = False, router=None, session_factory=None,
) -> dict:
    """Прогоняет граф B1 и возвращает финальный state (со scene_prompts).

    Args:
        niche: ниша.
        provider: целевой провайдер промптов (grok | kling | nano-banana).
        forced_topic: ручная тема (None → берётся из content_plan).
        subtitles_enabled: нужны ли субтитры.
        router: LLM-роутер (None → дефолтный).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный ProductionState как dict.
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: ProductionState = {
        "niche": niche, "topic": "", "provider": provider,
        "forced_topic": forced_topic, "plan_id": None,
        "subtitles_enabled": subtitles_enabled, "cast": [], "brief": None,
        "scene_prompts": [], "validation_attempts": 0, "errors": [],
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_production.py -v`
Expected: PASS (все узлы + e2e)

- [ ] **Step 5: Прогнать весь набор фабрики (B1 + фундамент — регресс)**

Run: `.venv/bin/pytest tests/test_factory_schemas.py tests/test_factory_validation.py tests/test_factory_memory_models.py tests/test_factory_planner.py tests/test_factory_b1_schemas.py tests/test_factory_b1_validation.py tests/test_factory_prompt_engineer.py tests/test_factory_production.py -v`
Expected: PASS (все — фундамент не сломан правками схем/валидатора)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/production_graph.py tests/test_factory_production.py
git commit -m "feat(content-factory): граф B1 (мозг линии) + run()

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Что НЕ входит в этот план (план B2)

- Генерация медиа: картинки (nano-banana), видео (grok/kling), озвучка (ElevenLabs), reference-кадры каста.
- ffmpeg-монтаж + прожиг субтитров по тумблеру.
- `persist_draft` в content_drafts, полная сборка Графа B (B1 + B2).
- Обновление рейтингов `prompt_library` по фидбэку (петля обучения на промптах).
