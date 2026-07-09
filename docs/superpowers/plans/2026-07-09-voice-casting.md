# Каст голосов контент-фабрики — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Озвучивать каждого персонажа голосом, подобранным по его полу/возрасту, разными голосами в диалоге (закрыть Дефект 2 и Дефект 3).

**Architecture:** Каст голосов ElevenLabs (`VOICE_CAST` в `media_config.py`) → детерминированная жадная функция `assign_voices(cast)` назначает персонажу `voice_id` при кастинге (`ensure_cast_node`), значение персистится в `content_heroes` → озвучка (`generate_voices_node`) выбирает голос по говорящему сцены (`cast_in_scene[0]`). Схема `Scene` НЕ меняется (диалог = чередование сцен).

**Tech Stack:** Python 3, Pydantic v2, SQLAlchemy + Alembic (PostgreSQL), pytest, httpx (мок в тестах через AsyncMock).

## Global Constraints

- Зона изоляции: трогать ТОЛЬКО `media_config.py`, `schemas.py`, `db/models.py`, новую Alembic-миграцию, `production_nodes.py` (ensure_cast_node), `hero_prompts.py`, `generate_voices_node`. НЕ трогать `generate_videos_node`, veo/kling, `VIDEO_*/VEO_*`, `screenwriter.py`.
- `TTS_MODEL="elevenlabs/text-to-dialogue-v3"`, `TTS_LANGUAGE="ru"` — НЕ менять.
- Легаси `TTS_VOICE` оставить в файле (не удалять мёртвый код без запроса), но в озвучке больше не использовать.
- Все команды из worktree: `/Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting`. Тесты: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest`.
- Перед каждым коммитом: `test "$(git branch --show-current)" = "feat/voice-casting"`.
- ВНЕ scope: диалог 2+ персонажей в одном кадре (короткометражки) — отдельный проект.
- voice_id выверены по докам, НЕ живьём (ключа KIE локально нет) — живая проверка на VPS постдеплойно.

---

### Task 1: Каст голосов и fallback в media_config.py

**Files:**
- Modify: `backend/agents/content/factory/media_config.py` (после блока TTS, ~строка 25)
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Produces: `VOICE_CAST: dict[str, list[str]]` (ключи `female_young`, `female_adult`, `male_young`, `male_adult`, `child`); `VOICE_FALLBACK: str`.

- [ ] **Step 1: Write the failing test**

В `tests/test_b2a_media_nodes.py` добавить:

```python
def test_voice_cast_groups_and_fallback():
    # каждая группа — непустой список voice_id (строки)
    for group in ("female_young", "female_adult", "male_young", "male_adult", "child"):
        ids = mc.VOICE_CAST[group]
        assert isinstance(ids, list) and ids and all(isinstance(v, str) and v for v in ids)
    # fallback — конкретный id, входящий в каст (не легаси EkK5)
    all_ids = {v for ids in mc.VOICE_CAST.values() for v in ids}
    assert mc.VOICE_FALLBACK in all_ids
    assert mc.VOICE_FALLBACK != mc.TTS_VOICE
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_voice_cast_groups_and_fallback -v`
Expected: FAIL — `AttributeError: module ... has no attribute 'VOICE_CAST'`

- [ ] **Step 3: Write minimal implementation**

В `media_config.py` после строки 25 (`TTS_LANGUAGE = "ru"`) добавить:

```python
# Каст голосов ElevenLabs (premade voice_id, мультиязычны — русский через v3).
# Группировка пол+возраст. voice_id выверены по докам ElevenLabs, живая проверка
# на VPS постдеплойно (KIE-обёртка должна принять premade-id; legacy EkK5 — community-голос).
VOICE_CAST: dict[str, list[str]] = {
    "female_young": ["21m00Tcm4TlvDq8ikWAM",   # Rachel — спокойный
                     "EXAVITQu4vr4xnSDxMaL",   # Bella — мягкий
                     "XrExE9yKIg1WjnnlVkGX"],  # Matilda — тёплый
    "female_adult": ["pMsXgVXv3BLzUgSXRplE"],  # Serena — приятный, зрелый
    "male_young":   ["ErXwobaYiN019PkySvjV",   # Antoni — универсальный
                     "TX3LPaxmHKxFdv7VOQHJ",   # Liam — нейтральный
                     "TxGEqnHWrfWFTfGW9XjX"],  # Josh — глубокий
    "male_adult":   ["pNInz6obpgDQGcFmaJgB",   # Adam — глубокий, зрелый
                     "onwK4e9ZLuTAKqWW03F9"],  # Daniel — диктор
    "child":        ["jBpfuIE2acCO8z3wKNLl",   # Gigi — детский
                     "zrHiDhphv9ZnVXBqCLjz"],  # Mimi — детский
}
# fallback при неопределённом поле — нейтральный ИЗ каста (НЕ легаси TTS_VOICE,
# он мужской → ломал бы женских персонажей со старыми записями)
VOICE_FALLBACK = "ErXwobaYiN019PkySvjV"  # Antoni
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_voice_cast_groups_and_fallback -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting
test "$(git branch --show-current)" = "feat/voice-casting" || exit 1
git add backend/agents/content/factory/media_config.py tests/test_b2a_media_nodes.py
git commit -m "feat(voice): каст голосов ElevenLabs + fallback"
```

---

### Task 2: assign_voices — жадное детерминированное назначение

**Files:**
- Create: `backend/agents/content/factory/voice_casting.py`
- Test: `tests/test_voice_casting.py`

**Interfaces:**
- Consumes: `VOICE_CAST`, `VOICE_FALLBACK` из Task 1; `HeroProfile` (с полями `gender`, `age`, `voice_id` — добавляются в Task 3, но здесь тестируем на объектах с этими атрибутами; Task 3 идёт до реального вызова).
- Produces: `assign_voices(cast: list[HeroProfile]) -> None` — мутирует `hero.voice_id` in place.

**Примечание:** Task 2 использует поля `gender/age/voice_id` у `HeroProfile`, которые добавляет Task 3. Чтобы Task 2 тестировался независимо, в его тесте определяем лёгкий стаб-класс с этими полями (не импортируем HeroProfile). Реальная интеграция — в Task 4.

- [ ] **Step 1: Write the failing test**

Создать `tests/test_voice_casting.py`:

```python
from dataclasses import dataclass, field
from backend.agents.content.factory.voice_casting import assign_voices
from backend.agents.content.factory import media_config as mc


@dataclass
class _Hero:
    gender: str = ""
    age: str = "adult"
    voice_id: str = ""
    role: str = ""


def test_two_same_group_get_different_voices():
    cast = [_Hero(gender="male", age="young", role="мастер"),
            _Hero(gender="male", age="young", role="клиент")]
    assign_voices(cast)
    assert cast[0].voice_id and cast[1].voice_id
    assert cast[0].voice_id != cast[1].voice_id  # Дефект 3: разные голоса


def test_group_exhaustion_cycles_within_group():
    # female_adult имеет 1 голос — двое получат один и тот же (цикл в группе, не чужой пол)
    cast = [_Hero(gender="female", age="adult"), _Hero(gender="female", age="adult")]
    assign_voices(cast)
    assert cast[0].voice_id == cast[1].voice_id
    assert cast[0].voice_id in mc.VOICE_CAST["female_adult"]


def test_unknown_group_uses_fallback():
    cast = [_Hero(gender="", age="adult")]
    assign_voices(cast)
    assert cast[0].voice_id == mc.VOICE_FALLBACK


def test_deterministic_same_input_same_output():
    c1 = [_Hero(gender="female", age="young"), _Hero(gender="female", age="young")]
    c2 = [_Hero(gender="female", age="young"), _Hero(gender="female", age="young")]
    assign_voices(c1); assign_voices(c2)
    assert [h.voice_id for h in c1] == [h.voice_id for h in c2]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_voice_casting.py -v`
Expected: FAIL — `ModuleNotFoundError: voice_casting`

- [ ] **Step 3: Write minimal implementation**

Создать `backend/agents/content/factory/voice_casting.py`:

```python
"""Детерминированное назначение voice_id персонажам каста.

Жадно проходит труппу: каждому персонажу — следующий свободный голос его группы
пол+возраст; при исчерпании группы циклимся внутри неё (повтор внутри пола лучше
чужого пола). Неизвестная группа → VOICE_FALLBACK. Чистая функция, мутирует cast
in place — вызывается один раз при кастинге, результат персистится в БД.
"""
from __future__ import annotations

from backend.agents.content.factory import media_config as cfg


def assign_voices(cast: list) -> None:
    """Назначает hero.voice_id каждому персонажу труппы (in place).

    Args:
        cast: список персонажей с атрибутами gender, age, voice_id.
    """
    used_per_group: dict[str, int] = {}
    for hero in cast:
        group = f"{hero.gender}_{hero.age}"
        pool = cfg.VOICE_CAST.get(group)
        if not pool:
            hero.voice_id = cfg.VOICE_FALLBACK
            continue
        i = used_per_group.get(group, 0)
        hero.voice_id = pool[i % len(pool)]
        used_per_group[group] = i + 1
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_voice_casting.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting
test "$(git branch --show-current)" = "feat/voice-casting" || exit 1
git add backend/agents/content/factory/voice_casting.py tests/test_voice_casting.py
git commit -m "feat(voice): assign_voices — жадное назначение голосов"
```

---

### Task 3: Поля gender/age/voice_id в схеме и БД + миграция

**Files:**
- Modify: `backend/agents/content/factory/schemas.py:12-28` (HeroProfile)
- Modify: `backend/db/models.py:673-688` (ContentHero)
- Create: `alembic/versions/20260709_1200_hero_voice_fields.py`
- Test: `tests/test_factory_schemas.py`

**Interfaces:**
- Consumes: —
- Produces: `HeroProfile.gender: str = ""`, `HeroProfile.age: str = "adult"`, `HeroProfile.voice_id: str = ""`; те же 3 колонки в `content_heroes`.

- [ ] **Step 1: Write the failing test**

В `tests/test_factory_schemas.py` добавить:

```python
def test_hero_profile_has_voice_fields():
    from backend.agents.content.factory.schemas import HeroProfile
    h = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    assert h.gender == "" and h.age == "adult" and h.voice_id == ""
    h2 = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="клиент",
                     gender="female", age="young", voice_id="X1")
    assert h2.gender == "female" and h2.age == "young" and h2.voice_id == "X1"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_factory_schemas.py::test_hero_profile_has_voice_fields -v`
Expected: FAIL — `AttributeError: 'HeroProfile' object has no attribute 'gender'`

- [ ] **Step 3: Write minimal implementation**

В `schemas.py` в классе `HeroProfile` после `role: str = ""` (строка 27) добавить:

```python
    gender: str = ""
    age: str = "adult"
    voice_id: str = ""
```

И в docstring HeroProfile (после строки про `role`) добавить строки:

```
        gender: пол роли ("male" | "female" | "") — для подбора голоса.
        age: возраст роли ("young" | "adult" | "child") — для подбора голоса.
        voice_id: назначенный voice_id ElevenLabs (консистентен между сценами).
```

В `db/models.py` в классе `ContentHero` после строки 688 (`ref_image_path`) добавить:

```python
    gender: Mapped[str] = mapped_column(String(16), nullable=False, server_default="")
    age: Mapped[str] = mapped_column(String(16), nullable=False, server_default="adult")
    voice_id: Mapped[str] = mapped_column(String(64), nullable=False, server_default="")
```

Создать `alembic/versions/20260709_1200_hero_voice_fields.py`:

```python
"""content_heroes: gender/age/voice_id для каста голосов

Revision ID: 20260709_1200
Revises: 20260708_1200
Create Date: 2026-07-09

"""
from alembic import op
import sqlalchemy as sa

revision = "20260709_1200"
down_revision = "20260708_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("content_heroes",
                  sa.Column("gender", sa.String(16), nullable=False, server_default=""))
    op.add_column("content_heroes",
                  sa.Column("age", sa.String(16), nullable=False, server_default="adult"))
    op.add_column("content_heroes",
                  sa.Column("voice_id", sa.String(64), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("content_heroes", "voice_id")
    op.drop_column("content_heroes", "age")
    op.drop_column("content_heroes", "gender")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_factory_schemas.py::test_hero_profile_has_voice_fields -v`
Expected: PASS

Проверить, что миграция линейна (head одна):
Run: `grep -rh "^down_revision" alembic/versions/*.py | grep -c "20260708_1200"`
Expected: `1` (только наша миграция ссылается на 20260708_1200)

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting
test "$(git branch --show-current)" = "feat/voice-casting" || exit 1
git add backend/agents/content/factory/schemas.py backend/db/models.py alembic/versions/20260709_1200_hero_voice_fields.py tests/test_factory_schemas.py
git commit -m "feat(voice): gender/age/voice_id в HeroProfile и content_heroes"
```

---

### Task 4: Кастинг назначает голоса + LLM даёт gender/age

**Files:**
- Modify: `backend/agents/content/factory/hero_prompts.py:8-13` (CAST_SYSTEM_PROMPT)
- Modify: `backend/agents/content/factory/production_nodes.py:109-142` (ensure_cast_node)
- Test: `tests/test_factory_production.py`

**Interfaces:**
- Consumes: `assign_voices` (Task 2); поля `gender/age/voice_id` (Task 3).
- Produces: `ensure_cast_node` возвращает cast с заполненным `voice_id`; пишет `gender/age/voice_id` в `content_heroes`.

- [ ] **Step 1: Write the failing test**

В `tests/test_factory_production.py`: обновить `_cast_json` — добавить gender/age каждому персонажу:

```python
def _cast_json():
    return json.dumps([
        {"name": "Иван", "role": "мастер", "appearance": "мужчина 40 лет, синяя роба, борода", "voice_desc": "низкий", "gender": "male", "age": "adult"},
        {"name": "Пётр", "role": "клиент", "appearance": "парень 25 лет, футболка, улыбка", "voice_desc": "звонкий", "gender": "male", "age": "young"},
    ])
```

Добавить два теста:

```python
def test_ensure_cast_assigns_voice_ids_on_generate():
    router = AsyncMock(); router.acomplete.return_value = _cast_json()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=[])))
    ids = [h.voice_id for h in out["cast"]]
    assert all(ids)                    # у всех есть голос
    assert len(set(ids)) == len(ids)   # разные голоса (Дефект 3)


def test_ensure_cast_backfills_voice_id_on_reuse():
    # существующий герой без voice_id → backfill при переиспользовании
    existing = [ContentHero(niche="sto", name="Аня", appearance="a"*25,
                            voice_desc="v", role="клиент", gender="female",
                            age="young", voice_id="")]
    router = AsyncMock()
    out = asyncio.run(pn.ensure_cast_node(
        _pstate(), router=router, session_factory=_factory(rows=existing)))
    router.acomplete.assert_not_called()
    assert out["cast"][0].voice_id in mc.VOICE_CAST["female_young"]
```

Убедиться, что в шапке теста есть импорты: `from backend.db.models import ContentHero`, `from backend.agents.content.factory import media_config as mc` (добавить если нет).

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_factory_production.py::test_ensure_cast_assigns_voice_ids_on_generate tests/test_factory_production.py::test_ensure_cast_backfills_voice_id_on_reuse -v`
Expected: FAIL — `voice_id` пустой / не заполняется

- [ ] **Step 3: Write minimal implementation**

В `hero_prompts.py` в `CAST_SYSTEM_PROMPT` (строки 8-13) заменить хвост про JSON-ключи, добавив gender/age:

```python
CAST_SYSTEM_PROMPT = (
    "Ты кастинг-директор для короткого видео о бизнесе. Придумай труппу "
    "персонажей для ниши: живых, узнаваемых людей с профессиональными ролями. "
    "У каждого — имя, роль, толстое описание внешности (50-80 слов: возраст, "
    "телосложение, одежда, черты лица) и тембр голоса. Верни JSON-массив "
    "объектов с ключами name, role, appearance, voice_desc, gender, age. "
    "gender — строго \"male\" или \"female\". age — строго \"young\" (до ~30), "
    "\"adult\" (30-60) или \"child\" (ребёнок). Пол и возраст должны "
    "соответствовать внешности персонажа."
)
```

В `production_nodes.py` в `ensure_cast_node`:

Путь переиспользования (строки 113-120) — читать новые поля и делать backfill:

```python
    if rows:
        cast = [
            HeroProfile(name=r.name, appearance=r.appearance,
                        voice_desc=r.voice_desc, role=r.role,
                        gender=r.gender, age=r.age, voice_id=r.voice_id)
            for r in rows
        ]
        # backfill: старые записи без voice_id (после миграции) — добираем и пишем в БД
        if any(not h.voice_id for h in cast):
            assign_voices(cast)
            with session_factory() as s:
                for h in cast:
                    for row in s.execute(
                        select(ContentHero)
                        .where(ContentHero.niche == state["niche"])
                        .where(ContentHero.role == h.role)
                    ).scalars().all():
                        row.voice_id = h.voice_id
                s.commit()
        logger.info("ensure_cast: reuse {} heroes for {}", len(cast), state["niche"])
        return {"cast": cast}
```

Путь генерации (строки 126-142) — парсить gender/age, звать assign_voices, писать все поля:

```python
    data = json.loads(_strip_json(raw))
    cast = [
        HeroProfile(name=d["name"], appearance=d["appearance"],
                    voice_desc=d["voice_desc"], role=d["role"],
                    gender=d.get("gender", ""), age=d.get("age", "adult"))
        for d in data
    ]
    assign_voices(cast)
    with session_factory() as s:
        for h in cast:
            row = ContentHero(
                niche=state["niche"], name=h.name, appearance=h.appearance,
                voice_desc=h.voice_desc, role=h.role,
                gender=h.gender, age=h.age, voice_id=h.voice_id,
            )
            row.id = uuid.uuid4()
            s.add(row)
        s.commit()
    logger.info("ensure_cast: generated {} heroes for {}", len(cast), state["niche"])
    return {"cast": cast}
```

Добавить импорт в шапку `production_nodes.py`:

```python
from backend.agents.content.factory.voice_casting import assign_voices
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_factory_production.py -v`
Expected: PASS (включая существующие тесты каста)

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting
test "$(git branch --show-current)" = "feat/voice-casting" || exit 1
git add backend/agents/content/factory/hero_prompts.py backend/agents/content/factory/production_nodes.py tests/test_factory_production.py
git commit -m "feat(voice): кастинг назначает voice_id, LLM даёт gender/age"
```

---

### Task 5: Озвучка выбирает голос по говорящему

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py:90-101` (generate_voices_node)
- Test: `tests/test_b2a_media_nodes.py`

**Interfaces:**
- Consumes: `HeroProfile.voice_id` (Task 3/4); `VOICE_FALLBACK` (Task 1).
- Produces: `generate_voices_node` шлёт в TTS-запрос voice говорящего персонажа сцены.

- [ ] **Step 1: Write the failing test**

В `tests/test_b2a_media_nodes.py` добавить (расширив хелперы локально в тесте):

```python
def test_voices_use_speaker_voice_id(monkeypatch):
    # два разных говорящих в соседних сценах → два разных voice (Дефект 3)
    fem = HeroProfile(name="Аня", appearance="a"*25, voice_desc="v", role="клиент",
                      gender="female", age="young", voice_id="FEM1")
    male = HeroProfile(name="Иван", appearance="b"*25, voice_desc="v", role="мастер",
                       gender="male", age="adult", voice_id="MALE1")
    s0 = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Здравствуйте", cast_in_scene=["мастер"])
    s1 = Scene(index=1, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Добрый день", cast_in_scene=["клиент"])
    brief = VideoBrief(niche="sto", topic="ТО", hero=male, world="W",
                       style_preset="cinematic", cast=[male, fem], scenes=[s0, s1])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    asyncio.run(mn.generate_voices_node(_gstate(brief=brief, niche="sto"), client=client))
    used = [c.kwargs["input"]["dialogue"][0]["voice"]
            for c in client.create_and_wait.call_args_list]
    assert used == ["MALE1", "FEM1"]  # голос по говорящему каждой сцены


def test_voices_fallback_when_no_voice_id(monkeypatch):
    hero = HeroProfile(name="X", appearance="a"*25, voice_desc="v", role="мастер")  # voice_id=""
    s0 = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
               duration_sec=2.0, dialogue="Тест", cast_in_scene=["мастер"])
    brief = VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                       style_preset="cinematic", cast=[hero], scenes=[s0])
    client = AsyncMock(); client.create_and_wait.return_value = ("http://x/v.mp3", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    asyncio.run(mn.generate_voices_node(_gstate(brief=brief, niche="sto"), client=client))
    voice = client.create_and_wait.call_args.kwargs["input"]["dialogue"][0]["voice"]
    assert voice == mc.VOICE_FALLBACK
```

- [ ] **Step 2: Run test to verify it fails**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py::test_voices_use_speaker_voice_id tests/test_b2a_media_nodes.py::test_voices_fallback_when_no_voice_id -v`
Expected: FAIL — используется хардкод `cfg.TTS_VOICE`, а не MALE1/FEM1/VOICE_FALLBACK

- [ ] **Step 3: Write minimal implementation**

В `media_nodes.py` в `generate_voices_node`, внутри цикла `for sc in brief.scenes:` после проверки `if not sc.dialogue` (строки 90-101), заменить блок вызова. Было:

```python
            url, _ = await client.create_and_wait(
                model=cfg.TTS_MODEL,
                input={"dialogue": [{"text": sc.dialogue, "voice": cfg.TTS_VOICE}],
                       "language_code": cfg.TTS_LANGUAGE},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
```

Стало:

```python
            # голос по говорящему сцены (cast_in_scene[0]); fallback — нейтральный из каста
            role = sc.cast_in_scene[0] if sc.cast_in_scene else None
            speaker = next((h for h in brief.cast if h.role == role), None)
            voice = speaker.voice_id if (speaker and speaker.voice_id) else cfg.VOICE_FALLBACK
            url, _ = await client.create_and_wait(
                model=cfg.TTS_MODEL,
                input={"dialogue": [{"text": sc.dialogue, "voice": voice}],
                       "language_code": cfg.TTS_LANGUAGE},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (включая существующие voice-тесты)

- [ ] **Step 5: Commit**

```bash
cd /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.worktrees/voice-casting
test "$(git branch --show-current)" = "feat/voice-casting" || exit 1
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(voice): озвучка выбирает голос по говорящему сцены"
```

---

### Task 6: Полный прогон тестов фабрики (регрессия)

**Files:** —

- [ ] **Step 1: Прогнать все тесты фабрики**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest tests/test_factory_production.py tests/test_b2a_media_nodes.py tests/test_factory_schemas.py tests/test_voice_casting.py -v`
Expected: всё PASS, 0 failed

- [ ] **Step 2: Прогнать весь тест-сьют (не сломали ли соседей)**

Run: `PYTHONPATH="$PWD" /Users/mihailgorbunov/Desktop/Project_AI_gigital_service/.venv/bin/python -m pytest -q`
Expected: не больше падений, чем до работы (baseline зафиксировать до Task 1). Новых падений в фабрике нет.

- [ ] **Step 3 (нет коммита — только фиксация)**

Если все зелёные — работа готова к ревью. Merge/деплой — действие Михаила. Живая проверка voice_id на VPS — постдеплойно.

---

## Постдеплойная проверка (Михаил, на VPS — вне этого плана)

Первый живой прогон ролика с диалогом двух персонажей → в KIE-логах убедиться, что
premade voice_id принимаются (нет 422 на поле `voice`), женский персонаж звучит женским
голосом, у разных персонажей разные голоса. Если premade-id отбиваются — заменить ID в
`VOICE_CAST` на выверенные (структура каста и вся логика остаются).
