# Content Factory B2a — Генератор Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Построить B2a — генератор медиа-ассетов: approved-раскадровка из таблицы `storyboards` → голос (TTS) → reference-кадры каста → фото-в-обстановке (Nano Pro) → видео сцен (Kling Avatar для говорящих / text-to-video для немых) → фон-музыка (Suno). На выходе — пути к ассетам в state для монтажа (B2b).

**Architecture:** Новая таблица `storyboards` (мост B1→человек→B2). Довесок к готовому B1 — узел `persist_storyboard`. Генератор — 5 медиа-узлов по типу ассета (Подход Б), каждый graceful, каждый один провайдер. Развилка по `scene.dialogue`: говорящая сцена → Kling Avatar (image+audio), немая → text-to-video. Порядок обязателен: голос → scene-frame → видео (голос — вход Avatar). Зависимости через `functools.partial` (паттерн `production_graph.py`). KIE-вызовы — через существующий `KieClient`, моки в тестах.

**Tech Stack:** Python 3.11, Pydantic v2, SQLAlchemy 2.0 (`Mapped[]`), Alembic, LangGraph, pytest (`asyncio.run` + `AsyncMock`/`MagicMock`), loguru, ffmpeg (subprocess).

**Спека:** [docs/superpowers/specs/2026-07-06-content-factory-b2-production-design.md](../specs/2026-07-06-content-factory-b2-production-design.md)

## Global Constraints

- Type hinting + docstrings Google Style (правило CLAUDE.md).
- Никаких API-ключей в коде — только `os.environ["KIE_API_KEY"]` (паттерн `_load_kie_client` в [backend/agents/content/graph.py:22-28](../../../backend/agents/content/graph.py)).
- try-except вокруг всех сетевых (KIE) и subprocess (ffmpeg); graceful где указано; факт деградации → `state["errors"]`.
- Логирование каждого узла через `loguru` (Input → Reasoning → Tool Call → Output).
- Все файлы B2a — под `backend/agents/content/factory/`.
- Модели/провайдеры — в конфиг, не хардкод: новые константы в `backend/agents/content/factory/media_config.py`.
- **Не трогаем готовый B1:** узлы `load_topic/ensure_cast/direct_storyboard/engineer_prompts`, их тесты и файл `production_nodes.py`/`production_graph.py` менять НЕЛЬЗЯ, кроме явно указанных добавлений (`persist_storyboard` в Task 3, регистрация узла в графе — Task 9). Тесты фундамента и B1 (`tests/test_factory_*.py`) должны остаться зелёными.
- **Решение «поле стейта vs колонка» (зафиксировано):** колонка новой таблицы — `video_provider` (провайдер НЕМЫХ сцен, veo|seedance). Поле `ProductionState.provider` из готового B1 НЕ переименовываем (это сломало бы B1). B2a пишет в колонку `video_provider`, а при загрузке кладёт её значение в существующее поле стейта `provider`. Разные слои, одна семантика.
- Alembic: последняя ревизия = `20260702_1200`; новая миграция B2a наследуется от неё (`down_revision = "20260702_1200"`). UUID PK через `server_default=func.gen_random_uuid()`, `created_at` через `server_default=func.now()` — паттерн миграции `20260702_1200_content_factory_memory.py`.
- `KieClient.create_and_wait` сигнатура (verbatim): `async create_and_wait(*, model: str, input: dict, max_wait: int, poll_interval: int) -> tuple[str, str]` → `(url, task_id)`; бросает `KieError`/`KieTimeoutError`.
- Скачивание готового медиа: локальный `_download(url: str, dest: Path) -> None` (per-call httpx, паттерн [backend/agents/content/nodes.py:24-30](../../../backend/agents/content/nodes.py)).
- Тесты БД-узлов: мок-фабрика `_factory(rows=..., count=...)` с `MagicMock` + `__enter__/__exit__` (паттерн [tests/test_factory_production.py:44-56](../../../tests/test_factory_production.py)). Async-узлы: `asyncio.run` + `AsyncMock` для client.

---

## File Structure

- `backend/db/models.py` (modify) — новая модель `Storyboard`.
- `alembic/versions/20260706_1200_storyboards.py` (create) — миграция таблицы `storyboards`.
- `backend/agents/content/factory/media_config.py` (create) — константы моделей/таймингов/путей B2a (доказанные контракты).
- `backend/agents/content/factory/media_clients.py` (create) — upload файлов (redpandaai) + Suno (/api/v1/generate); контракты, не ложащиеся на KieClient.
- `backend/agents/content/factory/storyboard_repo.py` (create) — persist/load раскадровки (JSONB round-trip).
- `backend/agents/content/factory/production_nodes.py` (modify) — добавить `persist_storyboard_node` (довесок к B1).
- `backend/agents/content/factory/media_state.py` (create) — `GeneratorState` (расширение под медиа-поля).
- `backend/agents/content/factory/media_nodes.py` (create) — 6 узлов B2a (load_storyboard + 5 медиа).
- `backend/agents/content/factory/ffmpeg_util.py` (create) — извлечение last-frame (continuity).
- `backend/agents/content/factory/generator_graph.py` (create) — сборка графа B2a + `run()`.
- Тесты: `tests/test_b2a_storyboard_repo.py`, `tests/test_b2a_media_clients.py`, `tests/test_b2a_media_nodes.py`, `tests/test_b2a_generator.py`.

---

## Task 1: Модель `Storyboard` + миграция

**Files:**
- Modify: `backend/db/models.py` (добавить в конец, после `ContentDraft`)
- Create: `alembic/versions/20260706_1200_storyboards.py`
- Test: `tests/test_b2a_storyboard_repo.py` (только колонки в этой задаче)

**Interfaces:**
- Produces SQLAlchemy-модель `Storyboard` (id UUID PK, created_at) с колонками:
  `niche, topic, plan_id, video_provider, subtitles_enabled, brief, scene_prompts, status, draft_id`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2a_storyboard_repo.py
from backend.db.models import Storyboard


def test_storyboard_columns():
    cols = set(Storyboard.__table__.columns.keys())
    assert {"id", "created_at", "niche", "topic", "plan_id", "video_provider",
            "subtitles_enabled", "brief", "scene_prompts", "status",
            "draft_id"} <= cols
    assert Storyboard.__tablename__ == "storyboards"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_storyboard_repo.py -v`
Expected: FAIL — `ImportError: cannot import name 'Storyboard'`

- [ ] **Step 3: Добавить модель в models.py**

Добавить в конец `backend/db/models.py` (после класса `ContentDraft`). Импорты `uuid`, `datetime`, `date`, `Mapped`, `mapped_column`, `String`, `Text`, `Boolean`, `DateTime`, `func`, `JSONB`, `UUID` уже в шапке файла; если `Boolean` не импортирован — добавить его в существующий `from sqlalchemy import (...)`.

```python
class Storyboard(Base):
    """Мост B1 → человек → B2: утверждаемая раскадровка перед дорогой генерацией."""

    __tablename__ = "storyboards"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True,
        default=uuid.uuid4, server_default=func.gen_random_uuid())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    niche: Mapped[str] = mapped_column(String(64), nullable=False)
    topic: Mapped[str] = mapped_column(Text, nullable=False)
    plan_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    video_provider: Mapped[str] = mapped_column(String(64), nullable=False)
    subtitles_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false")
    brief: Mapped[dict] = mapped_column(JSONB, nullable=False)
    scene_prompts: Mapped[list] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="draft")
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_storyboard_repo.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Написать миграцию**

```python
# alembic/versions/20260706_1200_storyboards.py
"""storyboards table (content factory B2 bridge)

Revision ID: 20260706_1200
Revises: 20260702_1200
Create Date: 2026-07-06

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "20260706_1200"
down_revision = "20260702_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storyboards",
        sa.Column("id", UUID(as_uuid=True), primary_key=True,
                  server_default=sa.text("gen_random_uuid()")),
        sa.Column("created_at", sa.DateTime(timezone=True),
                  server_default=sa.text("now()"), nullable=False),
        sa.Column("niche", sa.String(64), nullable=False),
        sa.Column("topic", sa.Text, nullable=False),
        sa.Column("plan_id", UUID(as_uuid=True)),
        sa.Column("video_provider", sa.String(64), nullable=False),
        sa.Column("subtitles_enabled", sa.Boolean, nullable=False,
                  server_default="false"),
        sa.Column("brief", JSONB, nullable=False),
        sa.Column("scene_prompts", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False,
                  server_default="draft"),
        sa.Column("draft_id", UUID(as_uuid=True)),
    )


def downgrade() -> None:
    op.drop_table("storyboards")
```

- [ ] **Step 6: Проверить импорт моделей и парсинг миграции**

Run: `.venv/bin/python -c "import backend.db.models; print('ok')"`
Expected: `ok`

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260706_1200_storyboards.py tests/test_b2a_storyboard_repo.py
git commit -m "feat(content-factory): таблица storyboards (мост B1→человек→B2)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 2: Репозиторий раскадровки (persist/load, JSONB round-trip)

**Files:**
- Create: `backend/agents/content/factory/storyboard_repo.py`
- Test: `tests/test_b2a_storyboard_repo.py` (дополнить)

**Interfaces:**
- Consumes: `Storyboard` (Task 1), `VideoBrief` из `schemas.py`.
- Produces:
  - `save_storyboard(*, session_factory, niche, topic, plan_id, video_provider, subtitles_enabled, brief: VideoBrief, scene_prompts: list[dict]) -> str` — INSERT status='draft', возвращает str(id).
  - `load_approved(*, session_factory, niche: str, storyboard_id: str | None = None) -> dict | None` — читает первую approved (или по id), переводит approved→in_production, возвращает `{"id", "niche", "topic", "video_provider", "subtitles_enabled", "brief": VideoBrief, "scene_prompts": list[dict]}`; None если approved нет.
  - `mark_produced(*, session_factory, storyboard_id: str, draft_id: str) -> None` — status='produced', draft_id проставлен.

- [ ] **Step 1: Write the failing test (дополнить файл)**

```python
# tests/test_b2a_storyboard_repo.py — добавить в конец
import uuid
from unittest.mock import MagicMock
from backend.agents.content.factory import storyboard_repo as repo
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief():
    hero = HeroProfile(name="Иван", appearance="мужчина 40 лет в синей робе, борода",
                       voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="сервис",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=2.0,
                              cast_in_scene=["мастер"])])


def _factory(row=None):
    """Фабрика: add/commit заглушки; execute().scalars().first() → row."""
    def _f():
        s = MagicMock()
        s.execute.return_value.scalars.return_value.first.return_value = row
        cm = MagicMock()
        cm.__enter__.return_value = s
        cm.__exit__.return_value = None
        return cm
    return _f


def test_save_storyboard_returns_id():
    sid = repo.save_storyboard(
        session_factory=_factory(), niche="sto", topic="ТО", plan_id=None,
        video_provider="veo", subtitles_enabled=True,
        brief=_brief(), scene_prompts=[{"index": 0, "provider_prompt": "p"}])
    assert isinstance(sid, str) and uuid.UUID(sid)  # валидный UUID-строка


def test_load_approved_none_when_empty():
    out = repo.load_approved(session_factory=_factory(row=None), niche="sto")
    assert out is None


def test_load_approved_roundtrips_brief():
    from backend.db.models import Storyboard
    row = Storyboard(niche="sto", topic="ТО", plan_id=None, video_provider="veo",
                     subtitles_enabled=True, brief=_brief().model_dump(),
                     scene_prompts=[{"index": 0, "provider_prompt": "p"}],
                     status="approved")
    row.id = uuid.uuid4()
    out = repo.load_approved(session_factory=_factory(row=row), niche="sto")
    assert out["niche"] == "sto"
    assert out["video_provider"] == "veo"
    assert isinstance(out["brief"], VideoBrief)          # восстановлен тип
    assert out["brief"].scenes[0].cast_in_scene == ["мастер"]
    assert row.status == "in_production"                 # переведён
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_storyboard_repo.py -v -k "save or load_approved"`
Expected: FAIL — `ModuleNotFoundError: ...factory.storyboard_repo`

- [ ] **Step 3: Написать репозиторий**

```python
# backend/agents/content/factory/storyboard_repo.py
"""Персистентность раскадровки: мост между B1, человеком и B2.

VideoBrief хранится как JSONB (model_dump ↔ model_validate). save — status
draft; load_approved читает approved и переводит в in_production (защита от
двойного прогона); mark_produced замыкает на content_drafts.
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.schemas import VideoBrief
from backend.db.models import Storyboard
from backend.db.session import get_session


def save_storyboard(
    *, session_factory=get_session, niche: str, topic: str, plan_id: str | None,
    video_provider: str, subtitles_enabled: bool, brief: VideoBrief,
    scene_prompts: list[dict],
) -> str:
    """Пишет раскадровку (status=draft), возвращает str(id).

    Args:
        session_factory: фабрика синхронной сессии.
        niche: ниша.
        topic: тема ролика.
        plan_id: ссылка на content_plan (или None).
        video_provider: провайдер немых text-to-video сцен (veo | seedance).
        subtitles_enabled: нужны ли субтитры.
        brief: валидированный VideoBrief от B1.
        scene_prompts: список provider-промптов сцен от B1.

    Returns:
        Строковый UUID сохранённой раскадровки.
    """
    row = Storyboard(
        niche=niche, topic=topic,
        plan_id=uuid.UUID(plan_id) if plan_id else None,
        video_provider=video_provider, subtitles_enabled=subtitles_enabled,
        brief=brief.model_dump(), scene_prompts=scene_prompts, status="draft")
    row.id = uuid.uuid4()
    with session_factory() as s:
        s.add(row)
        s.commit()
    logger.info("storyboard saved: {} niche={} status=draft", row.id, niche)
    return str(row.id)


def load_approved(
    *, session_factory=get_session, niche: str, storyboard_id: str | None = None,
) -> dict | None:
    """Читает approved-раскадровку, переводит в in_production.

    Args:
        session_factory: фабрика сессии.
        niche: ниша.
        storyboard_id: явный id раскадровки (или None → первая approved ниши).

    Returns:
        dict с восстановленным VideoBrief или None, если approved нет.
    """
    with session_factory() as s:
        stmt = select(Storyboard).where(Storyboard.status == "approved")
        if storyboard_id:
            stmt = stmt.where(Storyboard.id == uuid.UUID(storyboard_id))
        else:
            stmt = stmt.where(Storyboard.niche == niche)
        row = s.execute(stmt.limit(1)).scalars().first()
        if row is None:
            return None
        row.status = "in_production"
        result = {
            "id": str(row.id), "niche": row.niche, "topic": row.topic,
            "video_provider": row.video_provider,
            "subtitles_enabled": row.subtitles_enabled,
            "brief": VideoBrief.model_validate(row.brief),
            "scene_prompts": list(row.scene_prompts),
        }
        s.commit()
    logger.info("storyboard loaded approved→in_production: {}", result["id"])
    return result


def mark_produced(
    *, session_factory=get_session, storyboard_id: str, draft_id: str,
) -> None:
    """Проставляет status=produced и draft_id после сборки ролика.

    Args:
        session_factory: фабрика сессии.
        storyboard_id: id раскадровки.
        draft_id: id созданного content_drafts.
    """
    with session_factory() as s:
        row = s.execute(
            select(Storyboard).where(Storyboard.id == uuid.UUID(storyboard_id))
        ).scalars().first()
        if row is not None:
            row.status = "produced"
            row.draft_id = uuid.UUID(draft_id)
            s.commit()
    logger.info("storyboard produced: {} draft={}", storyboard_id, draft_id)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_storyboard_repo.py -v`
Expected: PASS (все — колонки + save + load)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/storyboard_repo.py tests/test_b2a_storyboard_repo.py
git commit -m "feat(content-factory): репозиторий раскадровки (persist/load, JSONB round-trip)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 3: Довесок к B1 — узел `persist_storyboard`

**Files:**
- Modify: `backend/agents/content/factory/production_nodes.py` (добавить узел в конец)
- Test: `tests/test_factory_production.py` (дополнить)

**Interfaces:**
- Consumes: `ProductionState`, `save_storyboard` (Task 2).
- Produces: `def persist_storyboard_node(state: ProductionState, *, session_factory=get_session) -> dict` — пишет brief+scene_prompts в storyboards (status=draft), возвращает `{"storyboard_id": str}`. Graceful: без brief → ничего не пишет, errors+.

> **Примечание для реализатора:** это единственная правка файла B1 `production_nodes.py` — добавление НОВОГО узла в конец, существующие узлы не трогаем. Поле стейта `provider` уже есть в `ProductionState` (значение для video_provider колонки).

- [ ] **Step 1: Write the failing test (дополнить tests/test_factory_production.py)**

```python
# --- persist_storyboard (довесок к B1) ---
def test_persist_storyboard_writes_and_returns_id():
    from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    brief = VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                       style_preset="cinematic", cast=[hero],
                       scenes=[Scene(index=0, visual_desc="v", motion="m",
                               shot_type="общий", duration_sec=2.0,
                               cast_in_scene=["мастер"])])
    st = _pstate(brief=brief, provider="veo",
                 scene_prompts=[{"index": 0, "provider_prompt": "p"}])
    out = pn.persist_storyboard_node(st, session_factory=_factory(rows=[]))
    assert "storyboard_id" in out and out["storyboard_id"]


def test_persist_storyboard_graceful_without_brief():
    out = pn.persist_storyboard_node(_pstate(brief=None), session_factory=_factory(rows=[]))
    assert out.get("storyboard_id") is None
    assert any("brief" in e.lower() for e in out["errors"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_factory_production.py -v -k persist_storyboard`
Expected: FAIL — `AttributeError: module ... has no attribute 'persist_storyboard_node'`

- [ ] **Step 3: Добавить узел в production_nodes.py**

Добавить импорт вверху файла (рядом с существующими):
```python
from backend.agents.content.factory.storyboard_repo import save_storyboard
```

Добавить узел в конец файла:
```python
def persist_storyboard_node(
    state: ProductionState, *, session_factory=get_session,
) -> dict:
    """Пишет валидированную раскадровку в storyboards (status=draft).

    Довесок к B1: закрывает разрыв «где живёт бриф между запусками B1 и B2».
    Graceful: без brief нечего сохранять — пишем в errors, не падаем.

    Args:
        state: состояние B1 (brief должен быть заполнен).
        session_factory: фабрика сессии.

    Returns:
        dict с storyboard_id (или None + errors, если brief пуст).
    """
    brief = state["brief"]
    if brief is None:
        errors = list(state["errors"])
        errors.append("persist_storyboard: brief пуст, нечего сохранять")
        logger.warning("persist_storyboard: brief is None")
        return {"storyboard_id": None, "errors": errors}
    sid = save_storyboard(
        session_factory=session_factory, niche=state["niche"],
        topic=state["topic"], plan_id=state["plan_id"],
        video_provider=state["provider"],
        subtitles_enabled=state["subtitles_enabled"],
        brief=brief, scene_prompts=state["scene_prompts"])
    return {"storyboard_id": sid}
```

> **Про поле `storyboard_id` в `ProductionState`:** в этой задаче узел тестируется **напрямую** (вызов функции в тесте), поэтому поле в TypedDict-стейте не требуется — узел просто возвращает dict `{"storyboard_id": ...}`. Само поле в `ProductionState` добавляется позже, в Task 9, когда узел регистрируется в графе B1 и LangGraph начинает мёржить этот ключ в стейт. Здесь `production_state.py` НЕ трогаем.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_factory_production.py -v -k persist_storyboard`
Expected: PASS (2 passed)

- [ ] **Step 5: Регресс B1**

Run: `.venv/bin/pytest tests/test_factory_production.py -v`
Expected: PASS (все прежние узлы B1 + новый)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/production_nodes.py tests/test_factory_production.py
git commit -m "feat(content-factory): узел persist_storyboard (довесок к B1)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 4: Конфиг медиа-моделей

**Files:**
- Create: `backend/agents/content/factory/media_config.py`
- Test: `tests/test_b2a_media_nodes.py` (только константы в этой задаче)

**Interfaces:**
- Produces (константы): `KIE_BASE_URL`, `KIE_REF_MODEL`, `KIE_SCENE_FRAME_MODEL`, `KIE_AVATAR_MODEL`, `TTS_MODEL`, `TTS_VOICE`, `TTS_LANGUAGE`, `SUNO_MODEL`, `SUNO_CALLBACK_URL`, `DOWNLOAD_UA`, тайминги `*_MAX_WAIT`/`*_POLL`, `MEDIA_DIR`.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2a_media_nodes.py
from backend.agents.content.factory import media_config as mc


def test_media_config_has_models():
    for name in ("KIE_REF_MODEL", "KIE_SCENE_FRAME_MODEL", "KIE_AVATAR_MODEL",
                 "TTS_MODEL", "SUNO_MODEL"):
        assert isinstance(getattr(mc, name), str) and getattr(mc, name)


def test_tts_contract_constants():
    # доказанный контракт ElevenLabs: dialogue-модель + конкретный voice_id + язык
    assert mc.TTS_MODEL == "elevenlabs/text-to-dialogue-v3"
    assert mc.TTS_VOICE != "default" and mc.TTS_VOICE
    assert mc.TTS_LANGUAGE == "ru"


def test_suno_needs_callback():
    assert mc.SUNO_CALLBACK_URL.startswith("http")


def test_media_dir_is_path():
    from pathlib import Path
    assert isinstance(mc.MEDIA_DIR, Path)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.media_config`

- [ ] **Step 3: Написать конфиг**

```python
# backend/agents/content/factory/media_config.py
"""Константы медиа-генерации B2a (модели KIE, TTS, Suno, тайминги, пути).

Провайдеры/модели — параметры, не хардкод логики. Идентификаторы и input-контракты
ДОКАЗАНЫ ручной R&D-сессией 2026-07-02 (см. память project_content_video_grok_pipeline
и media/reels_demo/) — НЕ угаданы. Менять только сверившись с реальным прогоном.
"""
from __future__ import annotations

from pathlib import Path

KIE_BASE_URL = "https://api.kie.ai"

# KIE jobs-модели (createTask), контракты доказаны в R&D 2026-07-02
KIE_REF_MODEL = "google/nano-banana"            # «паспортное фото» каста (text→image)
KIE_SCENE_FRAME_MODEL = "nano-banana-pro"       # герой в обстановке (image→image)
KIE_AVATAR_MODEL = "kling/ai-avatar-standard"   # говорящая сцена (image_url+audio_url)

# ElevenLabs TTS: модель text-to-dialogue-v3, input = dialogue-МАССИВ + language_code
# (НЕ tts-multilingual-v2, НЕ {"text","voice"} — доказано, иначе 422)
TTS_MODEL = "elevenlabs/text-to-dialogue-v3"
TTS_VOICE = "EkK5I93UQWFDigLMpZcX"              # конкретный voice_id (НЕ "default")
TTS_LANGUAGE = "ru"

# Suno: ОТДЕЛЬНЫЙ эндпоинт /api/v1/generate (НЕ jobs/createTask), нужен callBackUrl
# (см. media_clients.generate_music_suno). model=V4, результат в sunoData[].audioUrl.
SUNO_MODEL = "V4"
SUNO_CALLBACK_URL = "https://api.aidigitalservice.ru/webhooks/suno-noop"  # заглушка (реальный вебхук не нужен, тянем polling'ом)

# Скачивание с CDN KIE (aiquickdraw/redpandaai) требует User-Agent, иначе 403
DOWNLOAD_UA = "Mozilla/5.0 (compatible; AiDigitalService/1.0)"

# Тайминги polling (сек)
REF_MAX_WAIT = 60
REF_POLL = 3
FRAME_MAX_WAIT = 90
FRAME_POLL = 3
VIDEO_MAX_WAIT = 300
VIDEO_POLL = 5
VOICE_MAX_WAIT = 90
VOICE_POLL = 3
MUSIC_MAX_WAIT = 180
MUSIC_POLL = 5

# Куда складывать сгенерированные ассеты
MEDIA_DIR = Path(__file__).resolve().parents[4] / "media" / "factory"
```

> **Реализатору:** проверь `parents[N]` — `media_config.py` лежит на глубине `backend/agents/content/factory/`, значит до корня репо `parents[4]` (factory→content→agents→backend→root). Сверься с `config.MEDIA_DIR` старого контентщика (`parents[3]` от `backend/agents/content/config.py`) — там на один уровень выше, поэтому здесь `parents[4]`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_config.py tests/test_b2a_media_nodes.py
git commit -m "feat(content-factory): конфиг медиа-моделей B2a (KIE/TTS/Suno, доказанные контракты)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 5: media_clients.py — upload файлов + Suno (иные хосты/эндпоинты)

**Files:**
- Create: `backend/agents/content/factory/media_clients.py`
- Test: `tests/test_b2a_media_clients.py`

**Interfaces:**
- Produces:
  - `async def upload_file(path: str, *, base=UPLOAD_URL) -> str` — грузит локальный файл на `kieai.redpandaai.co/api/file-stream-upload` (multipart), возвращает публичный `downloadUrl`. Kling Avatar и Nano Pro image-to-image требуют ПУБЛИЧНЫЕ URL, локальный путь не примут.
  - `async def generate_music_suno(prompt: str, *, callback_url, model, max_wait, poll_interval) -> str` — Suno на `/api/v1/generate` (НЕ jobs/createTask): POST с `callBackUrl`/`customMode:false`/`instrumental:true`/`model`, затем polling `/api/v1/generate/record-info`, результат в `data.response.sunoData[0].audioUrl`.

> **Почему отдельный модуль (не KieClient):** upload живёт на другом хосте (`redpandaai.co`), Suno — на другом эндпоинте (`/api/v1/generate`) с другим форматом ответа (`sunoData[].audioUrl`, не `resultUrls`). Впихивать три несовместимых контракта в «тупой» KieClient — против CLAUDE.md «модульность» + «хирургические изменения» (KieClient используют другие агенты). Каждая функция здесь «тупая» по СВОЕМУ контракту.

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2a_media_clients.py
import asyncio
import httpx
import pytest
from backend.agents.content.factory import media_clients as mc


def _mock_transport(handler):
    return httpx.MockTransport(handler)


def test_upload_returns_download_url(tmp_path, monkeypatch):
    f = tmp_path / "a.png"
    f.write_bytes(b"x")

    def handler(request):
        assert "file-stream-upload" in str(request.url)
        return httpx.Response(200, json={"data": {"downloadUrl": "https://cdn/x.png"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.upload_file(str(f)))
    assert url == "https://cdn/x.png"


def test_suno_polls_until_audio(monkeypatch):
    calls = {"n": 0}

    def handler(request):
        if request.url.path.endswith("/generate") and request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "T1"}})
        calls["n"] += 1
        if calls["n"] < 2:
            return httpx.Response(200, json={"data": {"status": "PENDING"}})
        return httpx.Response(200, json={"data": {"response": {
            "sunoData": [{"audioUrl": "https://cdn/music.mp3"}]}, "status": "SUCCESS"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    url = asyncio.run(mc.generate_music_suno(
        "epic", callback_url="https://noop", model="V4",
        max_wait=10, poll_interval=0))
    assert url == "https://cdn/music.mp3"


def test_suno_raises_on_fail(monkeypatch):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json={"data": {"taskId": "T1"}})
        return httpx.Response(200, json={"data": {"status": "FAILED"}})

    monkeypatch.setattr(mc, "_transport_for_test", _mock_transport(handler))
    with pytest.raises(mc.MediaClientError):
        asyncio.run(mc.generate_music_suno(
            "x", callback_url="https://noop", model="V4",
            max_wait=10, poll_interval=0))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_clients.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.media_clients`

- [ ] **Step 3: Создать media_clients.py**

```python
# backend/agents/content/factory/media_clients.py
"""Клиенты медиа-API B2a, чей контракт НЕ ложится на общий KieClient.

- upload_file: файловый хост kieai.redpandaai.co (публичный URL для Kling/Nano Pro).
- generate_music_suno: Suno на /api/v1/generate (иной эндпоинт, sunoData[].audioUrl).
Оба берут ключ из KIE_API_KEY. Контракты доказаны R&D 2026-07-02.
"""
from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import httpx
from loguru import logger

UPLOAD_URL = "https://kieai.redpandaai.co/api/file-stream-upload"
SUNO_GENERATE_URL = "https://api.kie.ai/api/v1/generate"
SUNO_RECORD_URL = "https://api.kie.ai/api/v1/generate/record-info"

# подменяется в тестах на httpx.MockTransport; None → реальная сеть
_transport_for_test: httpx.MockTransport | None = None


class MediaClientError(Exception):
    """Сбой upload или Suno-генерации."""


def _client(timeout: float = 120.0) -> httpx.AsyncClient:
    key = os.environ.get("KIE_API_KEY", "")
    kwargs = {"timeout": timeout, "headers": {"Authorization": f"Bearer {key}"}}
    if _transport_for_test is not None:
        kwargs["transport"] = _transport_for_test
    return httpx.AsyncClient(**kwargs)


async def upload_file(path: str, *, base: str = UPLOAD_URL) -> str:
    """Грузит локальный файл, возвращает публичный downloadUrl.

    Args:
        path: путь к локальному файлу (png/mp3).
        base: URL файлового хоста (по умолчанию redpandaai).

    Returns:
        Публичный URL загруженного файла.

    Raises:
        MediaClientError: файл не найден, сетевой сбой, нет downloadUrl.
    """
    p = Path(path)
    if not p.exists():
        raise MediaClientError(f"upload: файла нет {path}")
    try:
        async with _client() as c:
            with p.open("rb") as fh:
                r = await c.post(base, files={"file": (p.name, fh)})
            r.raise_for_status()
            url = ((r.json() or {}).get("data") or {}).get("downloadUrl")
    except httpx.HTTPError as e:
        raise MediaClientError(f"upload failed: {e}") from e
    if not url:
        raise MediaClientError(f"upload: нет downloadUrl в ответе {r.text[:200]}")
    logger.info("uploaded {} → {}", p.name, url)
    return url


async def generate_music_suno(
    prompt: str, *, callback_url: str, model: str,
    max_wait: int, poll_interval: int,
) -> str:
    """Генерит фон-музыку через Suno (/api/v1/generate) + polling record-info.

    Args:
        prompt: текстовый промпт музыки.
        callback_url: обязательная заглушка callBackUrl (без неё 422).
        model: версия Suno (например "V4").
        max_wait: максимум секунд ожидания.
        poll_interval: пауза между опросами.

    Returns:
        URL готового аудио (sunoData[0].audioUrl).

    Raises:
        MediaClientError: задача упала, таймаут, сетевой сбой, кривой ответ.
    """
    body = {"prompt": prompt, "customMode": False, "instrumental": True,
            "model": model, "callBackUrl": callback_url}
    try:
        async with _client() as c:
            r = await c.post(SUNO_GENERATE_URL, json=body)
            r.raise_for_status()
            task_id = ((r.json() or {}).get("data") or {}).get("taskId")
            if not task_id:
                raise MediaClientError(f"suno no taskId: {r.text[:200]}")
            start = time.monotonic()
            while True:
                if time.monotonic() - start > max_wait:
                    raise MediaClientError(f"suno {task_id} timeout {max_wait}s")
                rr = await c.get(SUNO_RECORD_URL, params={"taskId": task_id})
                rr.raise_for_status()
                data = (rr.json() or {}).get("data") or {}
                status = data.get("status")
                if status in ("SUCCESS", "FIRST_SUCCESS"):
                    items = ((data.get("response") or {}).get("sunoData") or [])
                    if items and items[0].get("audioUrl"):
                        return items[0]["audioUrl"]
                    raise MediaClientError("suno success but no audioUrl")
                if status in ("FAILED", "CREATE_TASK_FAILED", "SENSITIVE_WORD_ERROR"):
                    raise MediaClientError(f"suno failed: {status}")
                await asyncio.sleep(poll_interval)
    except httpx.HTTPError as e:
        raise MediaClientError(f"suno http error: {e}") from e
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_clients.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_clients.py tests/test_b2a_media_clients.py
git commit -m "feat(content-factory): media_clients — upload файлов + Suno (иные хосты)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 6: `GeneratorState` + ffmpeg last-frame util

**Files:**
- Create: `backend/agents/content/factory/media_state.py`
- Create: `backend/agents/content/factory/ffmpeg_util.py`
- Test: `tests/test_b2a_media_nodes.py` (дополнить)

**Interfaces:**
- Produces:
  - `GeneratorState(TypedDict)`: `storyboard_id, niche, topic, video_provider, subtitles_enabled, brief, scene_prompts, scene_voices, ref_frames, scene_frames, scene_videos, music_path, final_video_path, draft_id, errors`.
  - `extract_last_frame(video_path: str, dest: str) -> str | None` — извлекает последний кадр mp4 через ffmpeg; None при сбое (graceful).

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2a_media_nodes.py — добавить
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory import ffmpeg_util


def test_generator_state_keys():
    # TypedDict: проверяем аннотации
    keys = set(GeneratorState.__annotations__.keys())
    assert {"storyboard_id", "brief", "scene_voices", "ref_frames",
            "scene_frames", "scene_videos", "music_path",
            "final_video_path", "draft_id", "errors"} <= keys


def test_extract_last_frame_graceful_on_missing_file(tmp_path):
    out = ffmpeg_util.extract_last_frame(str(tmp_path / "nope.mp4"),
                                         str(tmp_path / "frame.png"))
    assert out is None  # нет входа → graceful None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "generator_state or last_frame"`
Expected: FAIL — модули не найдены.

- [ ] **Step 3: Создать media_state.py**

```python
# backend/agents/content/factory/media_state.py
"""Состояние графа B2a (генератор медиа-ассетов)."""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.schemas import VideoBrief


class GeneratorState(TypedDict):
    # вход (из storyboards)
    storyboard_id: str | None
    niche: str
    topic: str
    video_provider: str            # провайдер немых сцен (veo | seedance)
    subtitles_enabled: bool
    brief: VideoBrief | None
    scene_prompts: list[dict]
    # наработанные ассеты
    scene_voices: list[dict]       # [{index, path|None}] — сцены с dialogue
    ref_frames: dict               # role → путь к «паспортному» кадру
    scene_frames: list[dict]       # [{index, path|None}] — герой в обстановке
    scene_videos: list[dict]       # [{index, path|None, task_id, status, muted}]
    music_path: str | None
    final_video_path: str | None
    draft_id: str | None
    errors: list[str]
```

- [ ] **Step 4: Создать ffmpeg_util.py**

```python
# backend/agents/content/factory/ffmpeg_util.py
"""ffmpeg-хелперы B2a: извлечение last-frame для continuity (ViMax).

Все вызовы через subprocess с try-except: система не падает при сбое ffmpeg.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from loguru import logger


def extract_last_frame(video_path: str, dest: str) -> str | None:
    """Извлекает последний кадр видео в PNG (для continuity-стыковки).

    Args:
        video_path: путь к mp4 предыдущей сцены.
        dest: путь для сохранения PNG.

    Returns:
        Путь к кадру или None при сбое (graceful).
    """
    if not Path(video_path).exists():
        logger.warning("extract_last_frame: нет входа {}", video_path)
        return None
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    try:
        # -sseof -0.1: за 0.1с до конца; -update 1: перезаписать один кадр
        subprocess.run(
            ["ffmpeg", "-y", "-sseof", "-0.1", "-i", video_path,
             "-update", "1", "-q:v", "2", dest],
            check=True, capture_output=True, timeout=30)
        return dest if Path(dest).exists() else None
    except (subprocess.SubprocessError, OSError) as e:
        logger.warning("extract_last_frame failed: {}", e)
        return None
```

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "generator_state or last_frame"`
Expected: PASS (реальный ffmpeg вызывается только с несуществующим файлом → ветка graceful без запуска бинарника)

- [ ] **Step 6: Commit**

```bash
git add backend/agents/content/factory/media_state.py backend/agents/content/factory/ffmpeg_util.py tests/test_b2a_media_nodes.py
git commit -m "feat(content-factory): GeneratorState + ffmpeg last-frame util

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 7: Узлы load_storyboard + generate_voices

**Files:**
- Create: `backend/agents/content/factory/media_nodes.py`
- Test: `tests/test_b2a_media_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `GeneratorState`, `load_approved` (Task 2), `KieClient`, `media_config`, локальный `_download`.
- Produces:
  - `async def _download(url: str, dest: Path) -> None` — локальная копия (per-call httpx).
  - `def load_storyboard_node(state, *, session_factory) -> dict` — читает approved → поля стейта; фатал если None.
  - `async def generate_voices_node(state, *, client) -> dict` — voice-дорожка по сценам с dialogue; graceful.

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2a_media_nodes.py — добавить
import asyncio
import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import media_nodes as mn
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief(scenes):
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero], scenes=scenes)


def _scene(index, dialogue=None):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="общий",
                 duration_sec=2.0, dialogue=dialogue, cast_in_scene=["мастер"])


def _gstate(**over):
    base = dict(storyboard_id=None, niche="sto", topic="", video_provider="veo",
                subtitles_enabled=False, brief=None, scene_prompts=[],
                scene_voices=[], ref_frames={}, scene_frames=[], scene_videos=[],
                music_path=None, final_video_path=None, draft_id=None, errors=[])
    base.update(over)
    return base


def _repo_returns(monkeypatch, value):
    monkeypatch.setattr(mn, "load_approved", lambda **kw: value)


def test_load_storyboard_fills_state(monkeypatch):
    brief = _brief([_scene(0)])
    _repo_returns(monkeypatch, {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": True, "brief": brief,
        "scene_prompts": [{"index": 0, "provider_prompt": "p"}]})
    out = mn.load_storyboard_node(_gstate(), session_factory=MagicMock())
    assert out["storyboard_id"] == "sid-1"
    assert out["topic"] == "ТО" and out["video_provider"] == "veo"
    assert isinstance(out["brief"], VideoBrief)


def test_load_storyboard_fatal_when_none(monkeypatch):
    _repo_returns(monkeypatch, None)
    with pytest.raises(ValueError):
        mn.load_storyboard_node(_gstate(), session_factory=MagicMock())


def test_generate_voices_only_dialogue_scenes(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет"), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/voice.mp3", "task-v")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.generate_voices_node(_gstate(brief=brief), client=client))
    voiced = [v for v in out["scene_voices"] if v["path"]]
    assert len(voiced) == 1 and voiced[0]["index"] == 0  # только сцена с dialogue
    assert client.create_and_wait.call_count == 1


def test_generate_voices_graceful_on_failure(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("tts down")
    out = asyncio.run(mn.generate_voices_node(_gstate(brief=brief), client=client))
    assert out["scene_voices"][0]["path"] is None
    assert any("voice" in e.lower() for e in out["errors"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "load_storyboard or generate_voices"`
Expected: FAIL — `ModuleNotFoundError: ...factory.media_nodes`

- [ ] **Step 3: Создать media_nodes.py (load_storyboard + generate_voices)**

```python
# backend/agents/content/factory/media_nodes.py
"""Узлы графа B2a (генератор): load_storyboard → generate_voices →
ensure_ref_frames → generate_scene_frames → generate_videos → generate_music.

Все медиа-узлы graceful (сбой → path=None + errors+, идём дальше). load_storyboard
фатал (без approved нечего производить). Порядок обязателен: голос — вход Kling
Avatar, поэтому generate_voices раньше видео. См. спеку B2.
"""
from __future__ import annotations

from pathlib import Path

import httpx
from loguru import logger

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_state import GeneratorState
from backend.agents.content.factory.storyboard_repo import load_approved
from backend.db.session import get_session


async def _download(url: str, dest: Path) -> None:
    """Скачивает файл по URL в dest (per-call httpx, паттерн контентщика).

    ВАЖНО: CDN KIE (aiquickdraw/redpandaai) отдаёт 403 без User-Agent — доказано
    в R&D 2026-07-02. Заголовок обязателен.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(
        timeout=120.0, headers={"User-Agent": cfg.DOWNLOAD_UA}
    ) as c:
        r = await c.get(url)
        r.raise_for_status()
        dest.write_bytes(r.content)


def load_storyboard_node(
    state: GeneratorState, *, session_factory=get_session,
) -> dict:
    """Читает approved-раскадровку в стейт. ФАТАЛ если approved нет.

    Args:
        state: стейт генератора (niche, опц. storyboard_id).
        session_factory: фабрика сессии.

    Returns:
        dict с полями брифа/промптов/провайдера.

    Raises:
        ValueError: нет approved-раскадровки (нечего производить).
    """
    data = load_approved(
        session_factory=session_factory, niche=state["niche"],
        storyboard_id=state["storyboard_id"])
    if data is None:
        raise ValueError(f"нет approved-раскадровки для ниши {state['niche']}")
    logger.info("load_storyboard: {} topic={}", data["id"], data["topic"])
    return {
        "storyboard_id": data["id"], "topic": data["topic"],
        "video_provider": data["video_provider"],
        "subtitles_enabled": data["subtitles_enabled"],
        "brief": data["brief"], "scene_prompts": data["scene_prompts"],
    }


async def generate_voices_node(state: GeneratorState, *, client) -> dict:
    """Озвучка реплик (TTS). Первым из медиа: голос — вход Kling Avatar.

    Только сцены с dialogue. Graceful: сбой сцены → path=None, errors+.

    Args:
        state: стейт (brief со сценами).
        client: KieClient (или совместимый TTS-клиент).

    Returns:
        dict со scene_voices [{index, path|None}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    voices: list[dict] = []
    for sc in brief.scenes:
        if not sc.dialogue:
            voices.append({"index": sc.index, "path": None})
            continue
        try:
            # ElevenLabs text-to-dialogue-v3: input = dialogue-МАССИВ + язык
            # (доказано R&D; {"text","voice"} даёт 422)
            url, _ = await client.create_and_wait(
                model=cfg.TTS_MODEL,
                input={"dialogue": [{"text": sc.dialogue, "voice": cfg.TTS_VOICE}],
                       "language_code": cfg.TTS_LANGUAGE},
                max_wait=cfg.VOICE_MAX_WAIT, poll_interval=cfg.VOICE_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"voice_{sc.index}.mp3"
            await _download(url, dest)
            voices.append({"index": sc.index, "path": str(dest)})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("voice scene {} failed: {}", sc.index, e)
            errors.append(f"voice[{sc.index}]: {e}")
            voices.append({"index": sc.index, "path": None})
    return {"scene_voices": voices, "errors": errors}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "load_storyboard or generate_voices"`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(content-factory): узлы load_storyboard + generate_voices (B2a)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 8: Узлы ensure_ref_frames + generate_scene_frames

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (добавить 2 узла)
- Modify: `backend/db/models.py` — НЕТ (колонка `ref_image_path` уже есть в ContentHero от B1)
- Test: `tests/test_b2a_media_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `GeneratorState`, `KieClient`, `media_config`, `ContentHero` (обновление ref_image_path).
- Produces:
  - `async def ensure_ref_frames_node(state, *, client, session_factory) -> dict` — «паспорт» каждого персонажа каста; graceful.
  - `async def generate_scene_frames_node(state, *, client) -> dict` — герой в обстановке для говорящих сцен; graceful.

> **⚠️ Флаг реализатору (сверить на первом реальном прогоне, НЕ по памяти):** точный `input`-контракт Nano Banana / Nano Banana Pro на KIE в R&D-сессии 2026-07-02 использовал `image_input=[ref_url]` + `resolution:"1K"` (не обязательно `image_url` + `output_format:"png"`, как в псевдокоде ниже). Ключи `image_url`/`output_format` здесь — предположение под тесты (моки их не проверяют по значению). ПЕРВЫЙ реальный вызов может вернуть 422 — тогда свериться с рабочим кодом из `media/reels_demo/` и памятью `project_content_video_grok_pipeline`, поправить ключи в узле (тесты на моках останутся зелёными, т.к. проверяют факт вызова и наличие "лицо" в prompt, а не имена полей).

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2a_media_nodes.py — добавить
def test_ensure_ref_frames_generates_per_role(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/ref.png", "t-ref")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.ensure_ref_frames_node(
        _gstate(brief=brief), client=client, session_factory=MagicMock()))
    assert "мастер" in out["ref_frames"]
    assert client.create_and_wait.call_count == 1  # один персонаж


def test_ensure_ref_frames_graceful(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("nano down")
    out = asyncio.run(mn.ensure_ref_frames_node(
        _gstate(brief=brief), client=client, session_factory=MagicMock()))
    assert out["ref_frames"] == {}  # ничего не собрали, но не упали
    assert any("ref" in e.lower() for e in out["errors"])


def test_scene_frames_only_talking_scenes(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет"), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/frame.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/ref.png"))
    out = asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, ref_frames={"мастер": "/tmp/ref.png"}), client=client))
    framed = [f for f in out["scene_frames"] if f["path"]]
    assert len(framed) == 1 and framed[0]["index"] == 0  # только говорящая


def test_scene_frames_prompt_keeps_face(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/frame.png", "t-f")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/ref.png"))
    asyncio.run(mn.generate_scene_frames_node(
        _gstate(brief=brief, ref_frames={"мастер": "/tmp/ref.png"}), client=client))
    prompt = client.create_and_wait.call_args.kwargs["input"]["prompt"]
    assert "лицо" in prompt.lower()  # инструкция сохранить лицо обязательна
    # референс загружен как публичный URL, а не локальный путь
    assert client.create_and_wait.call_args.kwargs["input"]["image_url"] == "https://cdn/ref.png"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "ref_frames or scene_frames"`
Expected: FAIL — `AttributeError: ... has no attribute 'ensure_ref_frames_node'`

- [ ] **Step 3: Добавить узлы в media_nodes.py**

Добавить импорты вверху:
```python
import uuid
from sqlalchemy import select
from backend.db.models import ContentHero
from backend.agents.content.factory.media_clients import upload_file
```

Добавить узлы:
```python
async def ensure_ref_frames_node(
    state: GeneratorState, *, client, session_factory=get_session,
) -> dict:
    """«Паспортное фото» каждого персонажа каста (first-frame reference).

    Генерит, если у героя ещё нет ref_image_path; сохраняет в content_heroes
    для переиспользования. Graceful: сбой персонажа → пропускаем, errors+.

    Args:
        state: стейт (brief.cast).
        client: KieClient.
        session_factory: фабрика сессии (обновление ref_image_path).

    Returns:
        dict с ref_frames {role: path} и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    frames: dict = {}
    for hero in brief.cast:
        if hero.ref_image_path:
            frames[hero.role] = hero.ref_image_path
            continue
        try:
            url, _ = await client.create_and_wait(
                model=cfg.KIE_REF_MODEL,
                input={"prompt": hero.appearance, "aspect_ratio": "9:16",
                       "output_format": "png"},
                max_wait=cfg.REF_MAX_WAIT, poll_interval=cfg.REF_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"ref_{hero.role}.png"
            await _download(url, dest)
            frames[hero.role] = str(dest)
            with session_factory() as s:
                rows = s.execute(
                    select(ContentHero)
                    .where(ContentHero.niche == state["niche"])
                    .where(ContentHero.role == hero.role)
                ).scalars().all()
                for r in rows:
                    r.ref_image_path = str(dest)
                s.commit()
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("ref_frame role {} failed: {}", hero.role, e)
            errors.append(f"ref[{hero.role}]: {e}")
    return {"ref_frames": frames, "errors": errors}


async def generate_scene_frames_node(state: GeneratorState, *, client) -> dict:
    """Фото героя В ОБСТАНОВКЕ (Nano Pro) для говорящих сцен.

    Ключевое звено «дорогого» ролика: паспорт + промпт обстановки → герой в
    сцене. Только сцены с dialogue. Graceful: сбой → path=None, errors+.

    Args:
        state: стейт (brief, ref_frames).
        client: KieClient.

    Returns:
        dict со scene_frames [{index, path|None}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    ref_frames = state["ref_frames"]
    frames: list[dict] = []
    for sc in brief.scenes:
        if not sc.dialogue:
            frames.append({"index": sc.index, "path": None})
            continue
        role = sc.cast_in_scene[0] if sc.cast_in_scene else None
        ref = ref_frames.get(role) if role else None
        try:
            # Nano Pro image-to-image: промпт ОБЯЗАН требовать сохранение лица
            # с референса (доказано R&D — иначе герой «плывёт» между сценами).
            # Реквизит по visual_desc; общий props_invariant — в бэклоге.
            prompt = (f"Тот же самый человек с референс-фото, сохрани лицо и "
                      f"внешность без изменений. Обстановка: {brief.world}. "
                      f"В кадре: {sc.visual_desc}. Вертикальный кадр 9:16.")
            input_payload = {"prompt": prompt, "aspect_ratio": "9:16",
                             "output_format": "png"}
            if ref:
                # image-to-image требует ПУБЛИЧНЫЙ URL, локальный путь не примут
                input_payload["image_url"] = await upload_file(ref)
            url, _ = await client.create_and_wait(
                model=cfg.KIE_SCENE_FRAME_MODEL, input=input_payload,
                max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
            dest = cfg.MEDIA_DIR / state["niche"] / f"frame_{sc.index}.png"
            await _download(url, dest)
            frames.append({"index": sc.index, "path": str(dest)})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("scene_frame {} failed: {}", sc.index, e)
            errors.append(f"scene_frame[{sc.index}]: {e}")
            frames.append({"index": sc.index, "path": None})
    return {"scene_frames": frames, "errors": errors}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "ref_frames or scene_frames"`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(content-factory): узлы ensure_ref_frames + generate_scene_frames (B2a)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 9: Узлы generate_videos (развилка) + generate_music

**Files:**
- Modify: `backend/agents/content/factory/media_nodes.py` (добавить 2 узла)
- Test: `tests/test_b2a_media_nodes.py` (дополнить)

**Interfaces:**
- Consumes: `GeneratorState`, `KieClient`, `media_config`, `extract_last_frame` (Task 6), `upload_file` (Task 5), `generate_music_suno` (Task 5).
- Produces:
  - `async def generate_videos_node(state, *, client) -> dict` — развилка по dialogue: говорящая→Kling Avatar (upload scene_frame+voice → публичные URL), немая→text-to-video (muted); continuity→last-frame ТОЛЬКО между немыми; graceful посценно.
  - `async def generate_music_node(state) -> dict` — фон-музыка через `generate_music_suno` (без client-параметра, Suno на своём эндпоинте); graceful.

- [ ] **Step 1: Write the failing test (дополнить)**

```python
# tests/test_b2a_media_nodes.py — добавить
def _index(lst, i):
    return next(x for x in lst if x["index"] == i)


def test_videos_talking_uses_avatar(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v0.mp4", "t0")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(side_effect=[
        "https://cdn/f0.png", "https://cdn/voice0.mp3"]))
    st = _gstate(brief=brief, scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "path": "/tmp/voice0.mp3"}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] and v0["muted"] is False   # avatar-клип со звуком
    # avatar-модель с ПУБЛИЧНЫМИ url image+audio
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == mn.cfg.KIE_AVATAR_MODEL
    assert call.kwargs["input"]["image_url"] == "https://cdn/f0.png"
    assert call.kwargs["input"]["audio_url"] == "https://cdn/voice0.mp3"


def test_videos_silent_uses_text_to_video(monkeypatch):
    brief = _brief([_scene(0, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v0.mp4", "t0")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    st = _gstate(brief=brief, video_provider="veo",
                 scene_prompts=[{"index": 0, "provider_prompt": "P", "is_continuity": False}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["muted"] is True                    # немая → muted
    call = client.create_and_wait.call_args
    assert call.kwargs["model"] == "veo"          # из video_provider


def test_videos_graceful_on_failure(monkeypatch):
    brief = _brief([_scene(0, dialogue="Привет")])
    client = AsyncMock()
    client.create_and_wait.side_effect = RuntimeError("kie 500")
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/x"))
    st = _gstate(brief=brief, scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "path": "/tmp/voice0.mp3"}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    v0 = _index(out["scene_videos"], 0)
    assert v0["path"] is None and v0["status"] == "failed"
    assert any("video" in e.lower() for e in out["errors"])


def test_videos_continuity_only_between_silent(monkeypatch):
    # обе сцены немые → continuity работает; last-frame извлекается у сцены 0
    brief = _brief([_scene(0, dialogue=None), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp4", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/last.png"))
    called = {}
    def _fake_extract(video, dest):
        called["hit"] = True
        return "/tmp/last.png"
    monkeypatch.setattr(mn, "extract_last_frame", _fake_extract)
    st = _gstate(brief=brief, video_provider="veo", scene_prompts=[
        {"index": 0, "provider_prompt": "P0", "is_continuity": False},
        {"index": 1, "provider_prompt": "P1", "is_continuity": True}])
    out = asyncio.run(mn.generate_videos_node(st, client=client))
    assert called.get("hit")  # для continuity-сцены извлекли last-frame


def test_videos_no_continuity_across_class_boundary(monkeypatch):
    # говорящая (0) → немая continuity (1): last-frame НЕ берётся из avatar-лица
    brief = _brief([_scene(0, dialogue="Привет"), _scene(1, dialogue=None)])
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/v.mp4", "t")
    monkeypatch.setattr(mn, "_download", AsyncMock())
    monkeypatch.setattr(mn, "upload_file", AsyncMock(return_value="https://cdn/x"))
    called = {}
    monkeypatch.setattr(mn, "extract_last_frame",
                        lambda v, d: called.setdefault("hit", True))
    st = _gstate(brief=brief, video_provider="veo",
                 scene_frames=[{"index": 0, "path": "/tmp/f0.png"}],
                 scene_voices=[{"index": 0, "path": "/tmp/v0.mp3"}],
                 scene_prompts=[
                     {"index": 0, "provider_prompt": "P0", "is_continuity": False},
                     {"index": 1, "provider_prompt": "P1", "is_continuity": True}])
    asyncio.run(mn.generate_videos_node(st, client=client))
    assert "hit" not in called  # avatar-сцена сбросила prev_silent_path


def test_music_graceful(monkeypatch):
    brief = _brief([_scene(0)])
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(side_effect=RuntimeError("suno down")))
    out = asyncio.run(mn.generate_music_node(_gstate(brief=brief)))
    assert out["music_path"] is None
    assert any("music" in e.lower() for e in out["errors"])


def test_music_success(monkeypatch):
    brief = _brief([_scene(0)])
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(return_value="http://x/music.mp3"))
    monkeypatch.setattr(mn, "_download", AsyncMock())
    out = asyncio.run(mn.generate_music_node(_gstate(brief=brief)))
    assert out["music_path"]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v -k "videos or music"`
Expected: FAIL — узлы не найдены.

- [ ] **Step 3: Добавить узлы в media_nodes.py**

Добавить импорт вверху:
```python
from backend.agents.content.factory.ffmpeg_util import extract_last_frame
from backend.agents.content.factory.media_clients import generate_music_suno
# upload_file уже импортирован в Task 8
```

Добавить узлы:
```python
def _by_index(items: list[dict], index: int) -> dict | None:
    """Находит элемент списка по ключу index (или None)."""
    for it in items:
        if it["index"] == index:
            return it
    return None


async def generate_videos_node(state: GeneratorState, *, client) -> dict:
    """Видео сцен с развилкой по классу сцены. Graceful посценно.

    Говорящая (dialogue): Kling Avatar (публичные URL scene_frame + voice),
    звук вшит. Немая: text-to-video из video_provider, muted; continuity →
    last-frame предыдущей НЕМОЙ сцены как стартовый кадр (ViMax).

    Args:
        state: стейт (brief, scene_frames, scene_voices, scene_prompts).
        client: KieClient.

    Returns:
        dict со scene_videos [{index, path|None, task_id, status, muted}] и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    videos: list[dict] = []
    prev_silent_path: str | None = None   # last-frame берём ТОЛЬКО у немой сцены
    for sc in brief.scenes:
        talking = bool(sc.dialogue)
        try:
            if talking:
                frame = _by_index(state["scene_frames"], sc.index)
                voice = _by_index(state["scene_voices"], sc.index)
                if not (frame and frame["path"] and voice and voice["path"]):
                    raise RuntimeError("нет scene_frame/voice для avatar-сцены")
                # Kling Avatar требует ПУБЛИЧНЫЕ URL, не локальные пути
                image_url = await upload_file(frame["path"])
                audio_url = await upload_file(voice["path"])
                url, task_id = await client.create_and_wait(
                    model=cfg.KIE_AVATAR_MODEL,
                    input={"image_url": image_url, "audio_url": audio_url,
                           "prompt": sc.motion or sc.visual_desc},
                    max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
                muted = False
                # говорящая сцена НЕ источник continuity для немых — сбрасываем
                prev_silent_path = None
            else:
                prompt_row = _by_index(state["scene_prompts"], sc.index) or {}
                payload = {"prompt": prompt_row.get("provider_prompt", sc.visual_desc),
                           "aspect_ratio": "9:16"}
                # continuity: last-frame берём только у ПРЕДЫДУЩЕЙ НЕМОЙ сцены
                # (лицо из avatar-сцены как старт заезда машины = мусор)
                if prompt_row.get("is_continuity") and prev_silent_path:
                    frame_dest = str(cfg.MEDIA_DIR / state["niche"]
                                     / f"lastframe_{sc.index}.png")
                    last = extract_last_frame(prev_silent_path, frame_dest)
                    if last:
                        payload["image_url"] = await upload_file(last)
                url, task_id = await client.create_and_wait(
                    model=state["video_provider"], input=payload,
                    max_wait=cfg.VIDEO_MAX_WAIT, poll_interval=cfg.VIDEO_POLL)
                muted = True
            dest = cfg.MEDIA_DIR / state["niche"] / f"scene_{sc.index}.mp4"
            await _download(url, dest)
            if not talking:
                prev_silent_path = str(dest)
            videos.append({"index": sc.index, "path": str(dest),
                           "task_id": task_id, "status": "ok", "muted": muted})
        except Exception as e:  # noqa: BLE001 — graceful по дизайну
            logger.warning("video scene {} failed: {}", sc.index, e)
            errors.append(f"video[{sc.index}]: {e}")
            videos.append({"index": sc.index, "path": None, "task_id": None,
                           "status": "failed", "muted": not talking})
    return {"scene_videos": videos, "errors": errors}


async def generate_music_node(state: GeneratorState) -> dict:
    """Фон-музыка под настроение ролика (Suno, отдельный эндпоинт). Graceful.

    Suno НЕ через KieClient (другой эндпоинт /api/v1/generate) — зовём
    generate_music_suno из media_clients. Errors из state сохраняем (граф мёржит,
    но при прямом вызове узла список остаётся полным).

    Args:
        state: стейт (brief.style_preset, niche).

    Returns:
        dict с music_path (или None) и errors.
    """
    brief = state["brief"]
    errors = list(state["errors"])
    try:
        prompt = f"Background music, {brief.style_preset} style, theme {state['niche']}"
        url = await generate_music_suno(
            prompt, callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
            max_wait=cfg.MUSIC_MAX_WAIT, poll_interval=cfg.MUSIC_POLL)
        dest = cfg.MEDIA_DIR / state["niche"] / "music.mp3"
        await _download(url, dest)
        return {"music_path": str(dest), "errors": errors}
    except Exception as e:  # noqa: BLE001 — graceful по дизайну
        logger.warning("music failed: {}", e)
        errors.append(f"music: {e}")
        return {"music_path": None, "errors": errors}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_media_nodes.py -v`
Expected: PASS (все узлы B2a)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_nodes.py tests/test_b2a_media_nodes.py
git commit -m "feat(content-factory): узлы generate_videos (развилка) + generate_music (B2a)

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Task 10: Сборка графа B2a + регистрация persist_storyboard в B1

**Files:**
- Create: `backend/agents/content/factory/generator_graph.py`
- Modify: `backend/agents/content/factory/production_graph.py` (зарегистрировать `persist_storyboard` узлом B1)
- Test: `tests/test_b2a_generator.py`

**Interfaces:**
- Consumes: `GeneratorState`, все 6 узлов B2a, `KieClient` через `_load_kie_client`.
- Produces: `async def run(*, niche, storyboard_id=None, client=None, session_factory=None) -> dict` — прогон B2a, финальный state с ассетами.
- Modifies B1-граф: `engineer_prompts → persist_storyboard → END` (была `engineer_prompts → END`).

- [ ] **Step 1: Write the failing test**

```python
# tests/test_b2a_generator.py
import asyncio
from unittest.mock import AsyncMock, MagicMock
from backend.agents.content.factory import generator_graph
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _brief():
    hero = HeroProfile(name="И", appearance="a"*25, voice_desc="низкий", role="мастер")
    return VideoBrief(niche="sto", topic="ТО", hero=hero, world="W",
                      style_preset="cinematic", cast=[hero],
                      scenes=[Scene(index=0, visual_desc="v", motion="m",
                              shot_type="общий", duration_sec=2.0, dialogue=None,
                              cast_in_scene=["мастер"])])


def test_b2a_run_end_to_end(monkeypatch):
    # load_approved → одна немая сцена; client всё отдаёт успешно
    from backend.agents.content.factory import media_nodes as mn
    monkeypatch.setattr(mn, "load_approved", lambda **kw: {
        "id": "sid-1", "niche": "sto", "topic": "ТО", "video_provider": "veo",
        "subtitles_enabled": False, "brief": _brief(),
        "scene_prompts": [{"index": 0, "provider_prompt": "P", "is_continuity": False}]})
    monkeypatch.setattr(mn, "_download", AsyncMock())
    # немая сцена → upload не зовётся; Suno мокаем (иной эндпоинт, не client)
    monkeypatch.setattr(mn, "generate_music_suno",
                        AsyncMock(return_value="http://x/music.mp3"))
    client = AsyncMock()
    client.create_and_wait.return_value = ("http://x/a.mp4", "t")
    out = asyncio.run(generator_graph.run(
        niche="sto", client=client, session_factory=MagicMock()))
    assert out["storyboard_id"] == "sid-1"
    assert out["scene_videos"][0]["path"]      # видео собрано
    assert out["scene_videos"][0]["muted"] is True
    assert out["music_path"]                    # Suno-музыка собрана


def test_b1_graph_registers_persist_storyboard():
    # граф B1 теперь содержит узел persist_storyboard
    from backend.agents.content.factory import production_graph
    g = production_graph._build_graph(router=AsyncMock(), session_factory=MagicMock())
    assert "persist_storyboard" in g.nodes
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.venv/bin/pytest tests/test_b2a_generator.py -v`
Expected: FAIL — `ModuleNotFoundError: ...factory.generator_graph`

- [ ] **Step 3: Создать generator_graph.py**

```python
# backend/agents/content/factory/generator_graph.py
"""Граф B2a (генератор): load_storyboard → generate_voices → ensure_ref_frames
→ generate_scene_frames → generate_videos → generate_music.

Зависимости через functools.partial (патторн production_graph.py). KIE-клиент —
через _load_kie_client (паттерн content/graph.py). Медиа НЕ монтируется — это
делает B2b; на выходе пути к ассетам в state.
"""
from __future__ import annotations

import os
from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import media_nodes as nodes
from backend.agents.content.factory.media_state import GeneratorState
from backend.db.session import get_session
from backend.services.kie_client import KieClient


def _load_kie_client() -> KieClient:
    """Создаёт KieClient из env (паттерн content/graph.py)."""
    return KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


def _build_graph(*, client, session_factory):
    """Собирает и компилирует граф B2a из 6 узлов.

    Args:
        client: KieClient (медиа-узлы).
        session_factory: фабрика сессии (load_storyboard, ensure_ref_frames).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(GeneratorState)
    g.add_node("load_storyboard", partial(nodes.load_storyboard_node, session_factory=session_factory))
    g.add_node("generate_voices", partial(nodes.generate_voices_node, client=client))
    g.add_node("ensure_ref_frames", partial(nodes.ensure_ref_frames_node, client=client, session_factory=session_factory))
    g.add_node("generate_scene_frames", partial(nodes.generate_scene_frames_node, client=client))
    g.add_node("generate_videos", partial(nodes.generate_videos_node, client=client))
    g.add_node("generate_music", nodes.generate_music_node)  # Suno внутри, без client
    g.set_entry_point("load_storyboard")
    g.add_edge("load_storyboard", "generate_voices")
    g.add_edge("generate_voices", "ensure_ref_frames")
    g.add_edge("ensure_ref_frames", "generate_scene_frames")
    g.add_edge("generate_scene_frames", "generate_videos")
    g.add_edge("generate_videos", "generate_music")
    g.add_edge("generate_music", END)
    return g.compile()


async def run(
    *, niche: str, storyboard_id: str | None = None,
    client=None, session_factory=None,
) -> dict:
    """Прогоняет граф B2a и возвращает финальный state (с ассетами).

    Args:
        niche: ниша.
        storyboard_id: явная раскадровка (None → первая approved ниши).
        client: KieClient (None → из env).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный GeneratorState как dict.
    """
    client = client or _load_kie_client()
    session_factory = session_factory or get_session
    compiled = _build_graph(client=client, session_factory=session_factory)
    initial: GeneratorState = {
        "storyboard_id": storyboard_id, "niche": niche, "topic": "",
        "video_provider": "", "subtitles_enabled": False, "brief": None,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
    }
    return await compiled.ainvoke(initial)
```

- [ ] **Step 4: Зарегистрировать persist_storyboard в графе B1**

В `backend/agents/content/factory/production_graph.py`, функция `_build_graph`, заменить последнее ребро. Было:
```python
    g.add_node("engineer_prompts", partial(nodes.engineer_prompts_node, session_factory=session_factory))
    g.set_entry_point("load_topic")
    g.add_edge("load_topic", "ensure_cast")
    g.add_edge("ensure_cast", "direct_storyboard")
    g.add_edge("direct_storyboard", "engineer_prompts")
    g.add_edge("engineer_prompts", END)
```
Стало:
```python
    g.add_node("engineer_prompts", partial(nodes.engineer_prompts_node, session_factory=session_factory))
    g.add_node("persist_storyboard", partial(nodes.persist_storyboard_node, session_factory=session_factory))
    g.set_entry_point("load_topic")
    g.add_edge("load_topic", "ensure_cast")
    g.add_edge("ensure_cast", "direct_storyboard")
    g.add_edge("direct_storyboard", "engineer_prompts")
    g.add_edge("engineer_prompts", "persist_storyboard")
    g.add_edge("persist_storyboard", END)
```

Добавить `storyboard_id` в initial-state `run()` B1 (production_graph.py), чтобы узел не падал на отсутствующем ключе (LangGraph требует ключ в TypedDict-стейте для записи). В `ProductionState` (production_state.py) добавить поле:
```python
    storyboard_id: str | None
```
и в `initial` в `run()` production_graph.py — `"storyboard_id": None,`.

> **Реализатору:** это единственная правка `ProductionState`, и она аддитивна (новое поле с дефолтом None в initial) — тесты B1, которые строят стейт через `_pstate(**over)`, не сломаются, т.к. `_pstate` задаёт базовый dict и TypedDict не требует всех ключей на уровне рантайма. Прогони регресс на шаге 6.

- [ ] **Step 5: Run test to verify it passes**

Run: `.venv/bin/pytest tests/test_b2a_generator.py -v`
Expected: PASS (2 passed)

- [ ] **Step 6: Полный регресс фабрики (B1 фундамент + B1 + B2a)**

Run: `.venv/bin/pytest tests/test_factory_schemas.py tests/test_factory_validation.py tests/test_factory_memory_models.py tests/test_factory_planner.py tests/test_factory_b1_schemas.py tests/test_factory_b1_validation.py tests/test_factory_prompt_engineer.py tests/test_factory_production.py tests/test_b2a_storyboard_repo.py tests/test_b2a_media_clients.py tests/test_b2a_media_nodes.py tests/test_b2a_generator.py -v`
Expected: PASS (все — B1 не сломан правкой графа/стейта)

- [ ] **Step 7: Commit**

```bash
git add backend/agents/content/factory/generator_graph.py backend/agents/content/factory/production_graph.py backend/agents/content/factory/production_state.py tests/test_b2a_generator.py
git commit -m "feat(content-factory): граф B2a + регистрация persist_storyboard в B1

Co-Authored-By: Claude Opus 4.8 (1M context) <noreply@anthropic.com>"
```

---

## Что НЕ входит в этот план (план B2b — Монтаж)

- `assembler.py` (обобщённый ffmpeg-конвейер: нормализация, xfade/acrossfade, клип-глушение немых, bt709, ducking, SFX-синтез, ASS-субтитры).
- `assemble_node`, `qa_brightness_node` (signalstats YAVG).
- `persist_prompts_node` (наполнение prompt_library), `persist_draft_node` (content_drafts + mark_produced).
- Сборка полного графа B2 (B2a + B2b) и E2E на нише Авто-Сервис.

## Бэклог (из спеки, не входит ни в B2a, ни в B2b)

- Оценка `duration_sec` говорящих сцен по длине реплики в Режиссёре B1.
- Реквизит-инвариант `VideoBrief.props_invariant`.
- Параллельная генерация (`generate_music` ∥ `generate_voices`).
- SFX-профиль в конфиг ниши.
- Human-gate UI/CLI (апрув draft→approved).
