# Надёжный фоновый produce — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Превратить синхронный 20-минутный `POST /produce` в фоновый job с наблюдаемостью, честным partial-итогом, настраиваемыми таймаутами и автоуборкой зависших задач.

**Architecture:** Копируем проверенный паттерн `HunterJob` — таблица `produce_jobs`, работа в FastAPI `BackgroundTasks`, heartbeat через `last_seen_at`, sanation на старте. Логику работника держим в отдельном модуле `agents/content/factory/produce_job.py`, эндпоинт остаётся тонким. Панель Streamlit — тонкий рендер статуса по кнопке.

**Tech Stack:** FastAPI (BackgroundTasks), SQLAlchemy + Alembic (PostgreSQL/JSONB), LangGraph-графы фабрики (director_run, generator_run_full), Streamlit (панель studio), pytest.

## Global Constraints

- Тонкий UI: вся логика в API, панель только рендерит (feedback_thin_ui). Никакого SQL/бизнес-логики в Streamlit.
- Система не падает от сбоя стороннего API — try/except вокруг работы, сбой → status=failed + error_msg.
- Никаких API-ключей в коде; таймауты через `os.environ.get(NAME, default)`.
- Type hinting + Google-style docstrings на новых функциях.
- Хирургические правки: не рефакторить соседний код.
- Ветка: `feat/produce-background-job` (уже создана от `feat/studio-subdomain`).
- Head миграций на момент старта: `20260708_1200`.

---

### Task 1: Модель `ProduceJob` + миграция

**Files:**
- Modify: `backend/db/models.py` (добавить класс `ProduceJob` после `HunterJob`, ~строка 508+)
- Create: `alembic/versions/20260709_1200_produce_jobs.py`
- Test: `tests/factory/test_produce_job_model.py`

**Interfaces:**
- Produces: `ProduceJob` (SQLAlchemy model, `__tablename__="produce_jobs"`) с полями:
  `id: UUID(pk)`, `status: str`, `script_id: UUID|None`, `stats: dict`,
  `started_at/last_seen_at: datetime`, `finished_at: datetime|None`,
  `error_msg: str|None`, `final_video_path: str|None`.

- [ ] **Step 1: Написать падающий тест на модель**

```python
# tests/factory/test_produce_job_model.py
"""Тест ORM-модели ProduceJob (таблица produce_jobs)."""
import uuid
from backend.db.models import ProduceJob


def test_produce_job_columns_exist():
    cols = {c.name for c in ProduceJob.__table__.columns}
    assert cols == {
        "id", "status", "script_id", "stats",
        "started_at", "last_seen_at", "finished_at",
        "error_msg", "final_video_path",
    }


def test_produce_job_tablename():
    assert ProduceJob.__tablename__ == "produce_jobs"


def test_produce_job_defaults_construct():
    j = ProduceJob(status="running", script_id=uuid.uuid4(), stats={})
    assert j.status == "running"
    assert j.stats == {}
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/factory/test_produce_job_model.py -v`
Expected: FAIL с `ImportError: cannot import name 'ProduceJob'`

- [ ] **Step 3: Добавить модель в models.py**

Найти конец класса `HunterJob` (перед следующим `class`). Вставить после него, скопировав стиль HunterJob (UUID pk, CheckConstraint на status). Импорты `uuid, JSONB, CheckConstraint, ForeignKey, Mapped, mapped_column, String, DateTime, func` уже есть в файле.

```python
class ProduceJob(Base):
    """Один запуск produce контент-фабрики — статус, статистика, heartbeat.

    Зеркалит HunterJob. `last_seen_at` обновляется работником в узловых
    точках; sanation на старте FastAPI закрывает зависшие running-job'ы.
    """

    __tablename__ = "produce_jobs"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    # 'running' / 'done' / 'done_partial' / 'failed'
    script_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("content_scripts.id", ondelete="SET NULL"),
        nullable=True,
    )
    stats: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    # {scenes_total, scenes_ok, scenes_failed:[idx], storyboard_id}
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_msg: Mapped[str | None] = mapped_column(String(512), nullable=True)
    final_video_path: Mapped[str | None] = mapped_column(String(512), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'done', 'done_partial', 'failed')",
            name="ck_produce_jobs_status",
        ),
    )
```

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/factory/test_produce_job_model.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Создать миграцию**

```python
# alembic/versions/20260709_1200_produce_jobs.py
"""produce_jobs table

Revision ID: 20260709_1200
Revises: 20260708_1200
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB

revision = "20260709_1200"
down_revision = "20260708_1200"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "produce_jobs",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, index=True),
        sa.Column("script_id", UUID(as_uuid=True),
                  sa.ForeignKey("content_scripts.id", ondelete="SET NULL"),
                  nullable=True),
        sa.Column("stats", JSONB, nullable=False, server_default="{}"),
        sa.Column("started_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True),
                  server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_msg", sa.String(512), nullable=True),
        sa.Column("final_video_path", sa.String(512), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'done_partial', 'failed')",
            name="ck_produce_jobs_status",
        ),
    )


def downgrade() -> None:
    op.drop_table("produce_jobs")
```

- [ ] **Step 6: Прогнать миграцию локально (проверить, что применяется)**

Run: `alembic upgrade head`
Expected: `Running upgrade 20260708_1200 -> 20260709_1200, produce_jobs table`

- [ ] **Step 7: Commit**

```bash
git add backend/db/models.py alembic/versions/20260709_1200_produce_jobs.py tests/factory/test_produce_job_model.py
git commit -m "feat(factory): модель и миграция produce_jobs (журнал задач)"
```

---

### Task 2: Таймауты в .env (media_config)

**Files:**
- Modify: `backend/agents/content/factory/media_config.py:36-41` (REF/FRAME/VIDEO MAX_WAIT)
- Test: `tests/factory/test_media_config_env.py`

**Interfaces:**
- Produces: `cfg.REF_MAX_WAIT`, `cfg.FRAME_MAX_WAIT`, `cfg.VIDEO_MAX_WAIT` теперь читаются из env с новыми дефолтами (180/180/600).

- [ ] **Step 1: Написать падающий тест**

```python
# tests/factory/test_media_config_env.py
"""Таймауты медиа-генерации читаются из env с поднятыми дефолтами."""
import importlib
import os


def _reload():
    import backend.agents.content.factory.media_config as m
    return importlib.reload(m)


def test_defaults_raised():
    for var in ("FACTORY_REF_MAX_WAIT", "FACTORY_FRAME_MAX_WAIT",
                "FACTORY_VIDEO_MAX_WAIT"):
        os.environ.pop(var, None)
    cfg = _reload()
    assert cfg.REF_MAX_WAIT == 180
    assert cfg.FRAME_MAX_WAIT == 180
    assert cfg.VIDEO_MAX_WAIT == 600


def test_env_override():
    os.environ["FACTORY_VIDEO_MAX_WAIT"] = "900"
    cfg = _reload()
    assert cfg.VIDEO_MAX_WAIT == 900
    os.environ.pop("FACTORY_VIDEO_MAX_WAIT", None)
    _reload()
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/factory/test_media_config_env.py -v`
Expected: FAIL (`assert 60 == 180`)

- [ ] **Step 3: Заменить хардкод на чтение из env**

В `media_config.py` добавить в начало (после `from pathlib import Path`):
```python
import os
```
Заменить блок таймингов (строки ~36-41):
```python
# Тайминги polling (сек). MAX_WAIT — из env (крутить на VPS без пересборки образа).
REF_MAX_WAIT = int(os.environ.get("FACTORY_REF_MAX_WAIT", "180"))
REF_POLL = 3
FRAME_MAX_WAIT = int(os.environ.get("FACTORY_FRAME_MAX_WAIT", "180"))
FRAME_POLL = 3
VIDEO_MAX_WAIT = int(os.environ.get("FACTORY_VIDEO_MAX_WAIT", "600"))
VIDEO_POLL = 5
```
(VOICE/MUSIC не трогаем.)

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/factory/test_media_config_env.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/media_config.py tests/factory/test_media_config_env.py
git commit -m "feat(factory): таймауты ref/frame/video в .env, дефолты 180/180/600"
```

---

### Task 3: Подсчёт partial-итога (чистая функция)

**Files:**
- Create: `backend/agents/content/factory/produce_job.py` (начинаем модуль с чистой функции)
- Test: `tests/factory/test_produce_job_summarize.py`

**Interfaces:**
- Produces: `summarize_produce(gstate: dict) -> dict` — возвращает
  `{"status": "done"|"done_partial"|"failed", "stats": {"scenes_total": int,
  "scenes_ok": int, "scenes_failed": list[int], "storyboard_id": str|None},
  "final_video_path": str|None}`.
  Правила: `failed` если `final_video_path` пуст; иначе `done` если нет павших,
  `done_partial` если есть.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/factory/test_produce_job_summarize.py
"""Подсчёт итога produce из финального GeneratorState."""
from backend.agents.content.factory.produce_job import summarize_produce


def _gstate(videos, final_path, sb="sb-1"):
    return {"scene_videos": videos, "final_video_path": final_path,
            "storyboard_id": sb}


def test_all_ok_is_done():
    videos = [{"index": 0, "path": "a.mp4", "status": "ok"},
              {"index": 1, "path": "b.mp4", "status": "ok"}]
    out = summarize_produce(_gstate(videos, "final.mp4"))
    assert out["status"] == "done"
    assert out["stats"]["scenes_ok"] == 2
    assert out["stats"]["scenes_failed"] == []
    assert out["final_video_path"] == "final.mp4"


def test_some_failed_is_partial():
    videos = [{"index": 0, "path": "a.mp4", "status": "ok"},
              {"index": 1, "path": None, "status": "failed"},
              {"index": 2, "path": "c.mp4", "status": "ok"}]
    out = summarize_produce(_gstate(videos, "final.mp4"))
    assert out["status"] == "done_partial"
    assert out["stats"]["scenes_total"] == 3
    assert out["stats"]["scenes_ok"] == 2
    assert out["stats"]["scenes_failed"] == [1]


def test_no_final_video_is_failed():
    videos = [{"index": 0, "path": None, "status": "failed"}]
    out = summarize_produce(_gstate(videos, None))
    assert out["status"] == "failed"
    assert out["final_video_path"] is None
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/factory/test_produce_job_summarize.py -v`
Expected: FAIL (`ModuleNotFoundError: produce_job`)

- [ ] **Step 3: Написать модуль с функцией**

```python
# backend/agents/content/factory/produce_job.py
"""Фоновый produce-job контент-фабрики: подсчёт итога + работник.

summarize_produce — чистая: финальный GeneratorState → статус/статистика.
run_produce_job — работник для BackgroundTasks (Task 4).
"""
from __future__ import annotations


def summarize_produce(gstate: dict) -> dict:
    """Считает итог produce из финального GeneratorState.

    Args:
        gstate: результат generator_run_full (scene_videos, final_video_path,
            storyboard_id).

    Returns:
        dict {status, stats:{scenes_total,scenes_ok,scenes_failed,storyboard_id},
        final_video_path}. status: failed (нет mp4) | done (все сцены ok) |
        done_partial (mp4 есть, часть сцен пуста).
    """
    videos = gstate.get("scene_videos") or []
    total = len(videos)
    failed = sorted(v["index"] for v in videos
                    if not v.get("path") or v.get("status") == "failed")
    ok = total - len(failed)
    final_path = gstate.get("final_video_path")
    stats = {
        "scenes_total": total, "scenes_ok": ok,
        "scenes_failed": failed, "storyboard_id": gstate.get("storyboard_id"),
    }
    if not final_path:
        status = "failed"
    elif failed:
        status = "done_partial"
    else:
        status = "done"
    return {"status": status, "stats": stats, "final_video_path": final_path}
```

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/factory/test_produce_job_summarize.py -v`
Expected: PASS (3 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/produce_job.py tests/factory/test_produce_job_summarize.py
git commit -m "feat(factory): summarize_produce — честный partial-итог"
```

---

### Task 4: Работник `run_produce_job` + heartbeat

**Files:**
- Modify: `backend/agents/content/factory/produce_job.py` (добавить работника + heartbeat + create/finalize хелперы)
- Test: `tests/factory/test_produce_job_worker.py`

**Interfaces:**
- Consumes: `summarize_produce` (Task 3), `ProduceJob` (Task 1),
  `director_run` (production_graph.run), `generator_run_full` (generator_graph.run_full),
  `effective_script`, `ContentScript`, `Storyboard`.
- Produces:
  - `create_produce_job(script_id: str, *, session_factory) -> str` — создаёт running-row, возвращает job_id (str).
  - `touch_job(job_id: str, *, session_factory) -> None` — обновляет last_seen_at.
  - `async run_produce_job(job_id: str, script_id: str, *, session_factory=get_session, director=director_run, generator=generator_run_full) -> None` — весь прогон, финализирует job.

- [ ] **Step 1: Написать падающий тест (работник финализирует job)**

```python
# tests/factory/test_produce_job_worker.py
"""Работник run_produce_job: прогон, heartbeat, финализация с partial."""
import uuid
import pytest
from backend.agents.content.factory import produce_job as pj
from backend.db.models import ProduceJob, ContentScript


# Валидный Script-JSONB (поля из script_schemas.Script: mode/topic/logline/
# tone/message/beats/aspect_ratio — сверено с реальной схемой).
_SCRIPT_JSON = {
    "mode": "sales_reels", "topic": "t", "logline": "l", "tone": "ok",
    "message": "m", "beats": [], "aspect_ratio": "9:16",
}


@pytest.fixture
def script_id(db_session_factory):
    """Создаёт chosen ContentScript, возвращает его id (str).

    ВАЖНО: aspect_ratio/topic/mode живут ВНУТРИ JSONB-колонки script
    (effective_script парсит Script из неё), НЕ отдельными колонками.
    Реальные колонки: mode, topic, script, status, variant_group.
    """
    sid = uuid.uuid4()
    with db_session_factory() as s:
        s.add(ContentScript(id=sid, mode="sales_reels", topic="t",
                            script=_SCRIPT_JSON, status="chosen",
                            variant_group=uuid.uuid4()))
        s.commit()
    return str(sid)


@pytest.mark.asyncio
async def test_worker_marks_done_partial(script_id, db_session_factory):
    async def fake_director(**kw):
        return {"storyboard_id": "sb-1"}

    async def fake_generator(**kw):
        return {"scene_videos": [{"index": 0, "path": "a.mp4", "status": "ok"},
                                 {"index": 1, "path": None, "status": "failed"}],
                "final_video_path": "final.mp4", "storyboard_id": "sb-1",
                "draft_id": "d-1"}

    job_id = pj.create_produce_job(script_id, session_factory=db_session_factory)
    await pj.run_produce_job(job_id, script_id, session_factory=db_session_factory,
                             director=fake_director, generator=fake_generator)
    with db_session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        assert job.status == "done_partial"
        assert job.final_video_path == "final.mp4"
        assert job.stats["scenes_failed"] == [1]
        assert job.finished_at is not None


@pytest.mark.asyncio
async def test_worker_no_storyboard_fails(script_id, db_session_factory):
    async def fake_director(**kw):
        return {"storyboard_id": None}

    job_id = pj.create_produce_job(script_id, session_factory=db_session_factory)
    await pj.run_produce_job(job_id, script_id, session_factory=db_session_factory,
                             director=fake_director, generator=None)
    with db_session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        assert job.status == "failed"
        assert "раскадров" in (job.error_msg or "").lower()
```

**Примечание для исполнителя:** фикстура `db_session_factory` должна давать
изолированную тестовую БД-сессию. Если такой фикстуры в `tests/conftest.py` ещё
нет — проверь, как это делают существующие factory-тесты (`tests/factory/`), и
переиспользуй их подход (не создавай новый паттерн). Колонки `ContentScript`
сверены с моделью: `mode, topic, script(JSONB), script_edited, status,
variant_group, lyrics_final, storyboard_id`. `aspect_ratio` — НЕ колонка, оно
внутри `script`-JSONB.

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/factory/test_produce_job_worker.py -v`
Expected: FAIL (`AttributeError: module has no attribute 'create_produce_job'`)

- [ ] **Step 3: Дописать работника в produce_job.py**

Добавить импорты и функции в `produce_job.py`:
```python
import uuid
from datetime import datetime, timezone

from loguru import logger

from backend.agents.content.factory.generator_graph import run_full as generator_run_full
from backend.agents.content.factory.production_graph import run as director_run
from backend.agents.content.factory.script_repo import effective_script
from backend.db.models import ContentScript, ProduceJob, Storyboard
from backend.db.session import get_session


def create_produce_job(script_id: str, *, session_factory=get_session) -> str:
    """Создаёт running produce-job, возвращает job_id (str)."""
    jid = uuid.uuid4()
    with session_factory() as s:
        s.add(ProduceJob(id=jid, status="running",
                         script_id=uuid.UUID(script_id), stats={}))
        s.commit()
    return str(jid)


def touch_job(job_id: str, *, session_factory=get_session) -> None:
    """Обновляет last_seen_at (heartbeat против sanation)."""
    with session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        if job is not None:
            job.last_seen_at = datetime.now(timezone.utc)
            s.commit()


def _finalize(job_id: str, *, session_factory, status: str,
              stats: dict | None = None, final_video_path: str | None = None,
              error_msg: str | None = None) -> None:
    """Проставляет терминальный статус job."""
    with session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        if job is None:
            return
        job.status = status
        job.finished_at = datetime.now(timezone.utc)
        if stats is not None:
            job.stats = stats
        if final_video_path is not None:
            job.final_video_path = final_video_path
        if error_msg is not None:
            job.error_msg = error_msg[:512]
        s.commit()


async def run_produce_job(
    job_id: str, script_id: str, *,
    session_factory=get_session,
    director=director_run, generator=generator_run_full,
) -> None:
    """Фоновый прогон produce: Режиссёр → storyboard → линия B2 → финализация.

    Любой сбой → status=failed + error_msg (система не падает).

    Args:
        job_id: id produce-job (running-row уже создан).
        script_id: id выбранного сценария.
        session_factory: фабрика сессии.
        director: production_graph.run (инъекция для тестов).
        generator: generator_graph.run_full (инъекция для тестов).
    """
    try:
        with session_factory() as s:
            row = s.get(ContentScript, uuid.UUID(script_id))
            if row is None:
                _finalize(job_id, session_factory=session_factory,
                          status="failed", error_msg="Сценарий не найден")
                return
            script = effective_script(row)
        niche = script.mode
        # 1) Режиссёр → раскадровка
        dstate = await director(niche=niche, forced_topic=script.topic,
                                script=script, aspect_ratio=script.aspect_ratio,
                                subtitles_enabled=False)
        storyboard_id = dstate.get("storyboard_id")
        if storyboard_id is None:
            _finalize(job_id, session_factory=session_factory, status="failed",
                      error_msg="Режиссёр не создал раскадровку")
            return
        touch_job(job_id, session_factory=session_factory)
        # 2) draft → approved
        with session_factory() as s:
            sb = s.get(Storyboard, uuid.UUID(storyboard_id))
            if sb is not None:
                sb.status = "approved"
                s.commit()
        # 3) линия B2 (долгая; heartbeat до старта — генерация одним вызовом)
        touch_job(job_id, session_factory=session_factory)
        gstate = await generator(niche=niche, storyboard_id=storyboard_id,
                                 aspect_ratio=script.aspect_ratio, mode=script.mode)
        # 4) замкнуть скрипт на storyboard
        with session_factory() as s:
            row2 = s.get(ContentScript, uuid.UUID(script_id))
            if row2 is not None:
                row2.status = "produced"
                row2.storyboard_id = uuid.UUID(storyboard_id)
                s.commit()
        # 5) итог
        summary = summarize_produce({**gstate, "storyboard_id": storyboard_id})
        _finalize(job_id, session_factory=session_factory,
                  status=summary["status"], stats=summary["stats"],
                  final_video_path=summary["final_video_path"])
    except Exception as e:  # noqa: BLE001 — система не падает
        logger.exception("produce job {} упал", job_id)
        _finalize(job_id, session_factory=session_factory, status="failed",
                  error_msg=str(e))
```

**Примечание:** если внутри генерации нужен более частый heartbeat (одна сцена >
порога sanation), это НЕ решается здесь — порог sanation в Task 6 берётся с
запасом больше суммарного времени одной генерации. Промежуточный heartbeat внутри
`generator_run_full` — вне границ этого захода.

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/factory/test_produce_job_worker.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/agents/content/factory/produce_job.py tests/factory/test_produce_job_worker.py
git commit -m "feat(factory): run_produce_job — фоновый работник produce + heartbeat"
```

---

### Task 5: Эндпоинты (POST фоновый + GET статус)

**Files:**
- Modify: `backend/api/screenwriter.py:171-221` (переписать `produce` на фоновый + добавить GET)
- Test: `tests/api/test_produce_endpoints.py`

**Interfaces:**
- Consumes: `create_produce_job`, `run_produce_job` (Task 4), `ProduceJob` (Task 1).
- Produces:
  - `POST /screenwriter/scripts/{script_id}/produce` → `202 {"job_id": str}`.
    Если для script уже есть running-job — возвращает его job_id (идемпотентность).
  - `GET /screenwriter/produce-jobs/{job_id}` → `{"status","stats","final_video_path","error_msg","started_at","finished_at"}` или 404.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/api/test_produce_endpoints.py
"""POST /produce ставит фоновый job (202+job_id); GET читает статус."""
import uuid
import pytest
from fastapi.testclient import TestClient
from backend.main import app
from backend.db.models import ProduceJob


@pytest.fixture
def client():
    return TestClient(app)


def test_produce_returns_job_id(client, monkeypatch, seeded_script_id):
    # работника подменяем — не гоняем реальную генерацию
    async def noop(*a, **k):
        return None
    monkeypatch.setattr("backend.api.screenwriter.run_produce_job", noop)
    r = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    assert r.status_code == 202
    assert "job_id" in r.json()


def test_produce_running_is_idempotent(client, monkeypatch, seeded_script_id,
                                       db_session_factory):
    async def noop(*a, **k):
        return None
    monkeypatch.setattr("backend.api.screenwriter.run_produce_job", noop)
    r1 = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    r2 = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    assert r1.json()["job_id"] == r2.json()["job_id"]


def test_get_job_status(client, db_session_factory):
    jid = uuid.uuid4()
    with db_session_factory() as s:
        s.add(ProduceJob(id=jid, status="done", stats={"scenes_ok": 5},
                        final_video_path="/x/final.mp4"))
        s.commit()
    r = client.get(f"/screenwriter/produce-jobs/{jid}")
    assert r.status_code == 200
    assert r.json()["status"] == "done"
    assert r.json()["final_video_path"] == "/x/final.mp4"


def test_get_job_404(client):
    r = client.get(f"/screenwriter/produce-jobs/{uuid.uuid4()}")
    assert r.status_code == 404
```

**Примечание для исполнителя:** фикстура `seeded_script_id` создаёт `chosen`
ContentScript ровно как `script_id` в Task 4 (колонки `mode, topic,
script(JSONB), status, variant_group`; `aspect_ratio` — внутри JSONB). Свери,
как existing `tests/api/` получают TestClient и БД — переиспользуй их
conftest-подход.

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/api/test_produce_endpoints.py -v`
Expected: FAIL (404 на POST — старый эндпоинт отдаёт другое / нет GET-роута)

- [ ] **Step 3: Переписать эндпоинт produce + добавить GET**

В `screenwriter.py` заменить импорты (добавить):
```python
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from backend.agents.content.factory.produce_job import (
    create_produce_job, run_produce_job,
)
from backend.db.models import ContentScript, ProduceJob, Storyboard
```
Заменить тело функции `produce` (строки 171-221) на:
```python
@router.post("/scripts/{script_id}/produce", status_code=202)
async def produce(script_id: str, background: BackgroundTasks,
                  db: Session = Depends(get_db)) -> dict:
    """Ставит производство ролика в фоновую очередь.

    Возвращает job_id мгновенно; работа идёт в BackgroundTasks. Статус —
    через GET /produce-jobs/{job_id}. Идемпотентно: если для script уже
    есть running-job, возвращает его.

    Args:
        script_id: UUID выбранного варианта.
        background: FastAPI BackgroundTasks.
        db: сессия БД.

    Returns:
        dict {job_id}.

    Raises:
        HTTPException 404: вариант не найден.
    """
    row = db.get(ContentScript, uuid.UUID(script_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Сценарий не найден")
    existing = db.execute(
        select(ProduceJob)
        .where(ProduceJob.script_id == uuid.UUID(script_id))
        .where(ProduceJob.status == "running")
    ).scalars().first()
    if existing is not None:
        return {"job_id": str(existing.id)}
    job_id = create_produce_job(script_id)
    background.add_task(run_produce_job, job_id, script_id)
    return {"job_id": job_id}


@router.get("/produce-jobs/{job_id}")
def produce_job_status(job_id: str, db: Session = Depends(get_db)) -> dict:
    """Статус фонового produce-job.

    Args:
        job_id: UUID job'а.
        db: сессия БД.

    Returns:
        dict со status/stats/final_video_path/error_msg/временами.

    Raises:
        HTTPException 404: job не найден.
    """
    job = db.get(ProduceJob, uuid.UUID(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job не найден")
    return {
        "status": job.status, "stats": job.stats,
        "final_video_path": job.final_video_path,
        "error_msg": job.error_msg,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }
```
Удалить теперь-неиспользуемые импорты, если после правки они осиротели
(например `director_run`/`generator_run_full`/`effective_script`, если больше
нигде в файле не зовутся — проверить grep'ом перед удалением).

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/api/test_produce_endpoints.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add backend/api/screenwriter.py tests/api/test_produce_endpoints.py
git commit -m "feat(api): фоновый POST /produce (202+job_id) + GET /produce-jobs/{id}"
```

---

### Task 6: Sanation зависших produce-job на старте

**Files:**
- Modify: `backend/agents/content/factory/produce_job.py` (добавить `sanate_stale_produce_jobs`)
- Modify: `backend/main.py:22-30` (вызвать sanation в startup-хуке рядом с hunter)
- Test: `tests/factory/test_produce_sanation.py`

**Interfaces:**
- Consumes: `ProduceJob` (Task 1).
- Produces: `sanate_stale_produce_jobs(stale_after_minutes: int = 25, *, session_factory=get_session) -> int` — running-job с древним last_seen_at → failed.

- [ ] **Step 1: Написать падающий тест**

```python
# tests/factory/test_produce_sanation.py
"""Sanation: зависший running produce-job на старте → failed."""
import uuid
from datetime import datetime, timedelta, timezone
from backend.agents.content.factory.produce_job import sanate_stale_produce_jobs
from backend.db.models import ProduceJob


def test_stale_running_marked_failed(db_session_factory):
    old = datetime.now(timezone.utc) - timedelta(minutes=60)
    jid = uuid.uuid4()
    with db_session_factory() as s:
        j = ProduceJob(id=jid, status="running", stats={})
        j.last_seen_at = old
        s.add(j)
        s.commit()
    n = sanate_stale_produce_jobs(stale_after_minutes=25,
                                  session_factory=db_session_factory)
    assert n == 1
    with db_session_factory() as s:
        assert s.get(ProduceJob, jid).status == "failed"


def test_fresh_running_untouched(db_session_factory):
    jid = uuid.uuid4()
    with db_session_factory() as s:
        s.add(ProduceJob(id=jid, status="running", stats={}))
        s.commit()
    n = sanate_stale_produce_jobs(stale_after_minutes=25,
                                  session_factory=db_session_factory)
    assert n == 0
    with db_session_factory() as s:
        assert s.get(ProduceJob, jid).status == "running"
```

- [ ] **Step 2: Запустить тест — убедиться, что падает**

Run: `pytest tests/factory/test_produce_sanation.py -v`
Expected: FAIL (`ImportError: cannot import name 'sanate_stale_produce_jobs'`)

- [ ] **Step 3: Добавить sanation в produce_job.py**

Добавить импорты `from datetime import timedelta` (datetime/timezone уже есть),
`from sqlalchemy import update`. Функция:
```python
def sanate_stale_produce_jobs(
    stale_after_minutes: int = 25, *, session_factory=get_session,
) -> int:
    """Закрыть зависшие running produce-job'ы на старте FastAPI.

    Порог с запасом больше времени одной генерации (одна veo-сцена до 10 мин),
    чтобы не убить живую задачу. last_seen_at старше порога → процесс мёртв.

    Args:
        stale_after_minutes: порог в минутах.
        session_factory: фабрика сессии.

    Returns:
        Число исправленных строк.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(ProduceJob)
            .where(ProduceJob.status == "running")
            .where(ProduceJob.last_seen_at < threshold)
            .values(status="failed", finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт")
        )
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Produce sanation: %d stale jobs → failed", count)
    return count
```

- [ ] **Step 4: Запустить тест — убедиться, что проходит**

Run: `pytest tests/factory/test_produce_sanation.py -v`
Expected: PASS (2 passed)

- [ ] **Step 5: Подключить в startup-хук main.py**

В `backend/main.py` в существующем `@app.on_event("startup")` хуке
([main.py:22](../../../backend/main.py#L22)) добавить рядом с `sanate_stale_jobs()`:
```python
from backend.agents.content.factory.produce_job import sanate_stale_produce_jobs
...
        sanate_stale_produce_jobs()
```
(внутри того же try/except — если упадёт, логируем и продолжаем, как hunter.)

- [ ] **Step 6: Прогнать весь factory+api набор — регрессия**

Run: `pytest tests/factory/ tests/api/test_produce_endpoints.py -q`
Expected: все зелёные

- [ ] **Step 7: Commit**

```bash
git add backend/agents/content/factory/produce_job.py backend/main.py tests/factory/test_produce_sanation.py
git commit -m "feat(factory): sanation зависших produce-job на старте (порог 25 мин)"
```

---

### Task 7: Панель studio — фоновый запуск + кнопка статуса

**Files:**
- Modify: `frontend/screenwriter_app.py:151-160` (кнопка запуска + блок статуса)
- Test: ручная проверка (Streamlit-UI; логику не тестируем — тонкий рендер)

**Interfaces:**
- Consumes: `POST /produce` (→ job_id), `GET /produce-jobs/{id}` (Task 5).

- [ ] **Step 1: Переписать кнопку запуска на фоновый режим**

Заменить блок «🚀 Запустить производство» (строки 151-160) на:
```python
    if st.button("🚀 Запустить производство", type="primary"):
        try:
            res = _post(f"/screenwriter/scripts/{sid}/produce", {})
            jid = res.get("job_id")
            st.session_state["produce_job_id"] = jid
            st.success(f"▶️ Задача запущена: `{jid[:8]}`. Работаю в фоне — "
                       f"нажми «Обновить статус» позже.")
        except httpx.HTTPError as e:
            st.error(f"Не удалось запустить: {e}")

    jid = st.session_state.get("produce_job_id")
    if jid:
        if st.button("🔄 Обновить статус"):
            try:
                job = _api_get(f"/screenwriter/produce-jobs/{jid}")
            except Exception:  # noqa: BLE001
                job = None
            if not job:
                st.warning("Статус недоступен.")
            elif job["status"] == "running":
                st.info("⏳ Ещё идёт…")
            elif job["status"] in ("done", "done_partial"):
                s = job.get("stats") or {}
                ok, total = s.get("scenes_ok", "?"), s.get("scenes_total", "?")
                if job["status"] == "done":
                    st.success(f"✅ Готово. Сцен {ok} из {total}.")
                else:
                    failed = s.get("scenes_failed") or []
                    st.warning(f"⚠️ Готово частично. Сцен {ok} из {total} "
                               f"(не вышли: {failed}).")
                if job.get("final_video_path"):
                    st.write(f"Файл: `{job['final_video_path']}`")
            elif job["status"] == "failed":
                st.error(f"❌ Упало: {job.get('error_msg') or 'unknown'}")
```

**Примечание для исполнителя (ВАЖНО):** в `screenwriter_app.py` GET-хелпера НЕТ
(сверено: есть только `_post` на строке 30 и `_patch` на строке 37). Код выше
зовёт `_api_get` — его надо ДОБАВИТЬ тонким по образцу `_post` (httpx.get →
`.json()`, тот же base-url и timeout). НЕ хардкодь httpx-вызов в теле UI —
выдели в хелпер (принцип тонкого UI). `PRODUCE_TIMEOUT_S` в `_post` для produce
больше не нужен (POST мгновенный) — вызов идёт с дефолтным коротким таймаутом.

- [ ] **Step 2: Ручная проверка синтаксиса**

Run: `python -c "import ast; ast.parse(open('frontend/screenwriter_app.py').read())"`
Expected: без ошибок (валидный Python)

- [ ] **Step 3: Commit**

```bash
git add frontend/screenwriter_app.py
git commit -m "feat(studio): фоновый запуск produce + кнопка «Обновить статус»"
```

---

### Task 8: E2e-верификация + .env-документация

**Files:**
- Modify: `.env.example` (если есть — добавить 3 FACTORY_* переменные с дефолтами)
- Verify: живой прогон

**Interfaces:** нет нового кода.

- [ ] **Step 1: Задокументировать env-переменные**

Если в репо есть `.env.example` / `docs`-раздел env — добавить:
```
# Таймауты медиа-генерации контент-фабрики (сек). Дефолты в media_config.py.
FACTORY_REF_MAX_WAIT=180
FACTORY_FRAME_MAX_WAIT=180
FACTORY_VIDEO_MAX_WAIT=600
```
Если `.env.example` нет — пропустить шаг (не создавать новый файл без нужды),
отметить в коммите Task 8, что переменные документированы в спеке.

- [ ] **Step 2: Весь тест-набор проекта — регрессия**

Run: `pytest -q`
Expected: не больше «красных», чем было до ветки (сверь с известными флаки из памяти — reengage 2 теста могут быть красными независимо).

- [ ] **Step 3: Прогнать /verify (драйв реального флоу)**

Использовать skill `verify`: поднять backend локально (порт 8001), `POST /produce`
на seed-сценарий → получить 202+job_id за <2 сек, `GET /produce-jobs/{id}` →
running, дождаться/подождать, статус меняется. Sanation: создать running-row с
древним last_seen_at, рестарт backend, статус → failed.

- [ ] **Step 4: Финальный commit (документация env, если была правка)**

```bash
git add -A
git commit -m "docs(factory): env-переменные таймаутов produce + e2e-верификация"
```

---

## Развёртывание на VPS (после мержа — вне TDD-цикла)

Заметка исполнителю/Михаилу, НЕ шаг плана:
1. `alembic upgrade head` на проде (создаст `produce_jobs`).
2. **Пересобрать образ streamlit** (панель Сценариста была на старом образе — правка Task 7 не подхватится без пересборки). Backend-образ — тоже пересборка (новый код produce_job).
3. При желании выставить `FACTORY_VIDEO_MAX_WAIT` в `/etc/ai-sdr/.env` (крутится без пересборки).
4. Прогнать один ролик через панель studio, убедиться в фоновом job'е и итоге.

## Связанные материалы

- Спека: `docs/superpowers/specs/2026-07-09-produce-background-job-design.md`
- Образец: `backend/agents/hunter/jobs.py` (sanate_stale_jobs), `HunterJob`.
- [[project_factory_quality_defects_20260709]], [[feedback_thin_ui]].
