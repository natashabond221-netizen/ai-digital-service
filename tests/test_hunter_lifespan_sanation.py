"""sanate_stale_jobs: running-job со старым last_seen_at → failed."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.jobs import sanate_stale_jobs
from backend.db.models import HunterJob
from backend.db.session import Base


@pytest.fixture()
def session_factory(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return Session_


def test_sanates_stale_running(session_factory):
    Session_ = session_factory
    stale_job_id = uuid.uuid4()
    fresh_job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    with Session_() as db:
        db.add(HunterJob(
            id=stale_job_id, status="running", params={}, stats={},
            started_at=now - timedelta(minutes=10),
            last_seen_at=now - timedelta(minutes=5),
        ))
        db.add(HunterJob(
            id=fresh_job_id, status="running", params={}, stats={},
            started_at=now, last_seen_at=now,
        ))
        db.commit()

    count = sanate_stale_jobs(stale_after_minutes=2)
    assert count == 1

    with Session_() as db:
        assert db.get(HunterJob, stale_job_id).status == "failed"
        assert db.get(HunterJob, stale_job_id).error_msg.startswith("heartbeat timeout")
        assert db.get(HunterJob, fresh_job_id).status == "running"


def test_sanate_idempotent(session_factory):
    Session_ = session_factory
    count1 = sanate_stale_jobs()
    count2 = sanate_stale_jobs()
    assert count1 == 0
    assert count2 == 0
