"""Sanation: зависший running produce-job на старте → failed."""
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.content.factory.produce_job import sanate_stale_produce_jobs
from backend.db.models import Base, ProduceJob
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


def test_stale_running_marked_failed(db_factory):
    old = datetime.now(timezone.utc) - timedelta(minutes=60)
    jid = uuid.uuid4()
    with db_factory() as s:
        j = ProduceJob(id=jid, status="running", stats={})
        j.last_seen_at = old
        s.add(j)
        s.commit()
    n = sanate_stale_produce_jobs(stale_after_minutes=25,
                                  session_factory=db_factory)
    assert n == 1
    with db_factory() as s:
        assert s.get(ProduceJob, jid).status == "failed"


def test_fresh_running_untouched(db_factory):
    jid = uuid.uuid4()
    with db_factory() as s:
        s.add(ProduceJob(id=jid, status="running", stats={}))
        s.commit()
    n = sanate_stale_produce_jobs(stale_after_minutes=25,
                                  session_factory=db_factory)
    assert n == 0
    with db_factory() as s:
        assert s.get(ProduceJob, jid).status == "running"
