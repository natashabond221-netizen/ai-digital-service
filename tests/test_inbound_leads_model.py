from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, InboundLead, InboundStatus
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    with SessionLocal() as s:
        yield s


def test_inbound_lead_defaults(session):
    row = InboundLead(email="cold@example.ru")
    session.add(row)
    session.commit()
    session.refresh(row)
    assert isinstance(row.id, uuid.UUID)
    assert row.status == InboundStatus.NEW
    assert row.roi_answers == {}
    assert row.utm == {}
    assert row.qualified_lead_inn is None
    assert row.created_at is not None
    assert row.last_activity_at is not None
