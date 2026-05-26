"""make_flush_callback батчит запись в БД: не чаще 1/5с или 1/10 лидов."""
from __future__ import annotations

import time
import uuid

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.jobs import make_flush_callback
from backend.agents.hunter.runner import HunterStats
from backend.db.models import HunterJob
from backend.db.session import Base


@pytest.fixture()
def job_in_db(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    job_id = uuid.uuid4()
    with Session_() as db:
        db.add(HunterJob(
            id=job_id, status="running",
            params={"okveds": ["69.10"]},
            stats={},
        ))
        db.commit()
    return job_id, Session_


def _get_stats(Session_, job_id):
    with Session_() as db:
        job = db.get(HunterJob, job_id)
        return dict(job.stats)


def test_flush_writes_after_10_items(job_in_db):
    job_id, Session_ = job_in_db
    flush = make_flush_callback(job_id, min_items=10, min_seconds=999)
    stats = HunterStats()
    for i in range(9):
        stats.fetched += 1
        flush(stats)
    # После 9 — БД ещё не должна обновиться (stats={}).
    assert _get_stats(Session_, job_id) == {}
    stats.fetched += 1  # 10-й
    flush(stats)
    written = _get_stats(Session_, job_id)
    assert written.get("fetched") == 10


def test_flush_writes_after_timeout(job_in_db, monkeypatch):
    job_id, Session_ = job_in_db
    fake_time = [1000.0]
    monkeypatch.setattr("backend.agents.hunter.jobs.time.monotonic", lambda: fake_time[0])
    flush = make_flush_callback(job_id, min_items=999, min_seconds=5)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats)
    assert _get_stats(Session_, job_id) == {}, "первый вызов не пишет"
    fake_time[0] += 6  # время прошло
    stats.fetched = 2
    flush(stats)
    assert _get_stats(Session_, job_id).get("fetched") == 2


def test_flush_force_writes_immediately(job_in_db):
    job_id, Session_ = job_in_db
    flush = make_flush_callback(job_id, min_items=999, min_seconds=999)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats, force=True)
    assert _get_stats(Session_, job_id).get("fetched") == 1


def test_flush_updates_last_seen_at(job_in_db):
    job_id, Session_ = job_in_db
    with Session_() as db:
        before = db.get(HunterJob, job_id).last_seen_at
    time.sleep(0.05)
    flush = make_flush_callback(job_id, min_items=1, min_seconds=0)
    stats = HunterStats()
    stats.fetched = 1
    flush(stats)
    with Session_() as db:
        after = db.get(HunterJob, job_id).last_seen_at
    assert after > before
