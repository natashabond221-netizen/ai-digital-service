"""Протекание 4 флагов провайдера: ScriptsIn → колонки content_scripts.

Тест-БД — SQLite in-memory через db_factory (как в test_produce_job_worker),
без боевого PG и без реального LLM. Проверяем ТОЛЬКО что значения из
ScriptsIn долетают до колонок content_scripts свежей группы.
"""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory import produce_job as pj
from backend.api.screenwriter import ScriptsIn, _persist_provider_flags
from backend.db.models import Base, ContentScript
from tests.conftest import register_sqlite_json_merge

_SCRIPT_JSON = {
    "mode": "sales_reels", "topic": "t", "logline": "l", "tone": "ok",
    "message": "m", "beats": [], "aspect_ratio": "9:16",
}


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


def _seed_group(db_factory, n: int = 3) -> str:
    """Создаёт n черновиков под общим variant_group, возвращает vg (str)."""
    vg = uuid.uuid4()
    with db_factory() as s:
        for _ in range(n):
            row = ContentScript(id=uuid.uuid4(), mode="sales_reels", topic="t",
                                script=_SCRIPT_JSON, status="draft", variant_group=vg)
            s.add(row)
        s.commit()
    return str(vg)


def test_persist_provider_flags_sets_all_rows(db_factory):
    """4 флага из ScriptsIn проставлены на все строки свежей группы."""
    vg = _seed_group(db_factory, n=3)
    body = ScriptsIn(mode="sales_reels", topic="t",
                     image_provider="openrouter", audio_provider="openrouter",
                     video_provider_platform="openrouter", video_model="seedance-1-5-pro")

    _persist_provider_flags(vg, body, session_factory=db_factory)

    with db_factory() as s:
        rows = s.execute(select(ContentScript).where(
            ContentScript.variant_group == uuid.UUID(vg))).scalars().all()
    assert len(rows) == 3
    assert all(r.image_provider == "openrouter" for r in rows)
    assert all(r.video_provider_platform == "openrouter" for r in rows)
    assert all(r.audio_provider == "openrouter" for r in rows)
    assert all(r.video_model == "seedance-1-5-pro" for r in rows)


def test_scripts_in_defaults_are_kie(db_factory):
    """Дефолты ScriptsIn — kie/wan-2.6; при их отсутствии в запросе."""
    vg = _seed_group(db_factory, n=2)
    body = ScriptsIn(mode="sales_reels", topic="t")

    _persist_provider_flags(vg, body, session_factory=db_factory)

    with db_factory() as s:
        rows = s.execute(select(ContentScript).where(
            ContentScript.variant_group == uuid.UUID(vg))).scalars().all()
    assert rows
    assert all(r.image_provider == "kie" for r in rows)
    assert all(r.video_provider_platform == "kie" for r in rows)
    assert all(r.audio_provider == "kie" for r in rows)
    assert all(r.video_model == "wan-2.6" for r in rows)


def test_worker_passes_provider_flags_to_director(db_factory):
    """4 флага провайдера из ContentScript долетают до director (produce_job)."""
    sid = uuid.uuid4()
    with db_factory() as s:
        s.add(ContentScript(
            id=sid, mode="sales_reels", topic="t", script=_SCRIPT_JSON,
            status="chosen", variant_group=uuid.uuid4(),
            image_provider="openrouter", audio_provider="openrouter",
            video_provider_platform="openrouter", video_model="seedance-1-5-pro"))
        s.commit()
    script_id = str(sid)
    captured = {}

    async def fake_director(**kw):
        captured.update(kw)
        return {"storyboard_id": None}

    async def fake_generator(**kw):
        return {"final_video_path": None}

    job_id = pj.create_produce_job(script_id, session_factory=db_factory)
    asyncio.run(pj.run_produce_job(
        job_id, script_id, session_factory=db_factory,
        director=fake_director, generator=fake_generator))

    assert captured["image_provider"] == "openrouter"
    assert captured["audio_provider"] == "openrouter"
    assert captured["video_provider_platform"] == "openrouter"
    assert captured["video_model"] == "seedance-1-5-pro"
