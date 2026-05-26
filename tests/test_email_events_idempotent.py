"""Идемпотентность email_events по event_id (PK).

Использует in-memory SQLite + conftest-shim для JSONB→JSON, чтобы
работать с реальными ORM-моделями. См. docstring в tests/conftest.py.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.db.models import Base, EmailEvent, Lead, LeadStage


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Lead(inn="1234567890", name="Тест ООО", stage=LeadStage.SENT))
        s.commit()
        yield s


def _make_event(event_id: str, event_type: str, **kw) -> EmailEvent:
    """Helper — always supplies payload={} so SQLite doesn't need ::jsonb cast."""
    return EmailEvent(
        event_id=event_id,
        inn="1234567890",
        event_type=event_type,
        event_at=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
        payload={},
        **kw,
    )


def test_email_event_inserts(db: Session) -> None:
    db.add(_make_event("uns_evt_001", "opened"))
    db.commit()
    assert db.get(EmailEvent, "uns_evt_001") is not None


def test_email_event_duplicate_event_id_raises(db: Session) -> None:
    db.add(_make_event("uns_evt_002", "opened"))
    db.commit()
    db.add(_make_event("uns_evt_002", "clicked"))  # same event_id → IntegrityError
    with pytest.raises(IntegrityError):
        db.commit()
