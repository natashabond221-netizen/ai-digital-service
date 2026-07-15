"""Sanation: зависший running song-job на старте → failed."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory.song_job import sanate_stale_song_jobs
from backend.db.models import Base, SongJob


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


def test_stale_running_marked_failed(db_factory):
    old = datetime.now(timezone.utc) - timedelta(minutes=60)
    jid = uuid.uuid4()
    with db_factory() as s:
        j = SongJob(id=jid, status="running", stage="suno")
        j.last_seen_at = old
        s.add(j)
        s.commit()
    n = sanate_stale_song_jobs(stale_after_minutes=25,
                               session_factory=db_factory)
    assert n == 1
    with db_factory() as s:
        job = s.get(SongJob, jid)
        assert job.status == "failed"
        assert job.stage == "failed"


def test_fresh_running_untouched(db_factory):
    jid = uuid.uuid4()
    with db_factory() as s:
        s.add(SongJob(id=jid, status="running", stage="suno"))
        s.commit()
    n = sanate_stale_song_jobs(stale_after_minutes=25,
                               session_factory=db_factory)
    assert n == 0
    with db_factory() as s:
        assert s.get(SongJob, jid).status == "running"
