"""Работник run_produce_job: прогон, heartbeat, финализация с partial."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import produce_job as pj
from backend.db.models import Base, ContentScript, ProduceJob
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


# Валидный Script-JSONB (поля из script_schemas.Script: mode/topic/logline/
# tone/message/beats/aspect_ratio — сверено с реальной схемой).
_SCRIPT_JSON = {
    "mode": "sales_reels", "topic": "t", "logline": "l", "tone": "ok",
    "message": "m", "beats": [], "aspect_ratio": "9:16",
}


@pytest.fixture
def script_id(db_factory):
    """Создаёт chosen ContentScript, возвращает его id (str).

    ВАЖНО: aspect_ratio/topic/mode живут ВНУТРИ JSONB-колонки script
    (effective_script парсит Script из неё), НЕ отдельными колонками.
    Реальные колонки: mode, topic, script, status, variant_group.
    """
    sid = uuid.uuid4()
    with db_factory() as s:
        s.add(ContentScript(id=sid, mode="sales_reels", topic="t",
                            script=_SCRIPT_JSON, status="chosen",
                            variant_group=uuid.uuid4()))
        s.commit()
    return str(sid)


def test_worker_marks_done_partial(script_id, db_factory):
    async def fake_director(**kw):
        return {"storyboard_id": "sb-1"}

    async def fake_generator(**kw):
        return {"scene_videos": [{"index": 0, "path": "a.mp4", "status": "ok"},
                                 {"index": 1, "path": None, "status": "failed"}],
                "final_video_path": "final.mp4", "storyboard_id": "sb-1",
                "draft_id": "d-1"}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=fake_generator))
    with db_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        assert job.status == "done_partial"
        assert job.final_video_path == "final.mp4"
        assert job.stats["scenes_failed"] == [1]
        assert job.finished_at is not None


def test_worker_passes_subtitles_enabled_true_for_sales_reels(script_id, db_factory):
    captured = {}

    async def fake_director(**kw):
        captured.update(kw)
        return {"storyboard_id": "sb-1"}

    async def fake_generator(**kw):
        return {"scene_videos": [], "final_video_path": "final.mp4",
                "storyboard_id": "sb-1", "draft_id": "d-1"}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=fake_generator))
    assert captured["subtitles_enabled"] is True


def test_worker_passes_subtitles_enabled_false_for_music_clip(db_factory):
    sid = uuid.uuid4()
    music_script = {**_SCRIPT_JSON, "mode": "music_clip"}
    with db_factory() as s:
        s.add(ContentScript(id=sid, mode="music_clip", topic="t",
                            script=music_script, status="chosen",
                            variant_group=uuid.uuid4()))
        s.commit()
    script_id = str(sid)

    captured = {}

    async def fake_director(**kw):
        captured.update(kw)
        return {"storyboard_id": "sb-1"}

    async def fake_generator(**kw):
        return {"scene_videos": [], "final_video_path": "final.mp4",
                "storyboard_id": "sb-1", "draft_id": "d-1"}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=fake_generator))
    assert captured["subtitles_enabled"] is False


def test_worker_no_storyboard_fails(script_id, db_factory):
    async def fake_director(**kw):
        return {"storyboard_id": None}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=None))
    with db_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        assert job.status == "failed"
        assert "раскадров" in (job.error_msg or "").lower()


def test_worker_stops_after_storyboard_when_gate_on(script_id, db_factory):
    """С гейтом воркер останавливается ДО генерации: дорогая часть не запущена."""
    from backend.db.models import Storyboard

    called = {"generator": False}

    async def fake_director(**kw):
        sb_id = uuid.uuid4()
        with db_factory() as s:
            s.add(Storyboard(id=sb_id, niche="sales_reels", topic="t",
                             video_provider="grok", subtitles_enabled=True,
                             brief={}, scene_prompts=[], status="draft"))
            s.commit()
        return {"storyboard_id": str(sb_id)}

    async def fake_generator(**kw):
        called["generator"] = True
        return {}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=fake_generator,
                                   approve_gate=True))
    assert called["generator"] is False
    with db_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        assert job.status == "awaiting"
        assert job.stats["storyboard_id"]
        sb = s.get(Storyboard, uuid.UUID(job.stats["storyboard_id"]))
        assert sb.status == "draft"   # робот НЕ утверждает за человека


def test_worker_without_gate_keeps_auto_approve(script_id, db_factory):
    """Без гейта поведение прежнее — обратная совместимость."""
    from backend.db.models import Storyboard

    async def fake_director(**kw):
        sb_id = uuid.uuid4()
        with db_factory() as s:
            s.add(Storyboard(id=sb_id, niche="sales_reels", topic="t",
                             video_provider="grok", subtitles_enabled=True,
                             brief={}, scene_prompts=[], status="draft"))
            s.commit()
        return {"storyboard_id": str(sb_id)}

    async def fake_generator(**kw):
        return {"scene_videos": [], "final_video_path": "final.mp4",
                "storyboard_id": "sb-1", "draft_id": "d-1"}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(job_id, script_id, session_factory=db_factory,
                                   director=fake_director, generator=fake_generator))
    with db_factory() as s:
        assert s.get(ProduceJob, uuid.UUID(job_id)).status == "done"
