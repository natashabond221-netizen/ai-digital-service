"""Идемпотентность email_events по event_id (PK).

Тест-фикстура поднимает sqlite-память. Поскольку Base.metadata содержит
таблицы с JSONB (leads.features и др.), которые SQLite не знает, мы
создаём только те таблицы, которые нужны для теста, используя
изолированный MetaData с SQLite-совместимыми вариантами типов.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import sqlalchemy as sa
from sqlalchemy import JSON, create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

# ---------------------------------------------------------------------------
# Минимальная схема для sqlite-теста
# ---------------------------------------------------------------------------

_meta = sa.MetaData()

_leads_lite = sa.Table(
    "leads",
    _meta,
    sa.Column("inn", sa.String(12), primary_key=True),
    sa.Column("name", sa.String(512), nullable=False),
    sa.Column("stage", sa.String(32), nullable=False),
)

_email_events_lite = sa.Table(
    "email_events",
    _meta,
    sa.Column("event_id", sa.String(64), primary_key=True),
    sa.Column(
        "inn",
        sa.String(12),
        sa.ForeignKey("leads.inn", ondelete="CASCADE"),
        nullable=False,
    ),
    sa.Column("provider_message_id", sa.String(64), nullable=True),
    sa.Column("event_type", sa.String(32), nullable=False),
    sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column(
        "received_at",
        sa.DateTime(timezone=True),
        server_default=sa.func.now(),
        nullable=False,
    ),
    sa.Column("payload", JSON, nullable=False, server_default="'{}'"),
)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    _meta.create_all(engine)
    with Session(engine) as s:
        s.execute(
            _leads_lite.insert().values(inn="1234567890", name="Тест ООО", stage="sent")
        )
        s.commit()
        yield s


def test_email_event_inserts(db: Session) -> None:
    db.execute(
        _email_events_lite.insert().values(
            event_id="uns_evt_001",
            inn="1234567890",
            event_type="opened",
            event_at=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
            payload={},
        )
    )
    db.commit()
    row = db.execute(
        sa.select(_email_events_lite).where(
            _email_events_lite.c.event_id == "uns_evt_001"
        )
    ).first()
    assert row is not None


def test_email_event_duplicate_event_id_raises(db: Session) -> None:
    db.execute(
        _email_events_lite.insert().values(
            event_id="uns_evt_002",
            inn="1234567890",
            event_type="opened",
            event_at=datetime(2026, 5, 25, 12, 0, tzinfo=timezone.utc),
            payload={},
        )
    )
    db.commit()
    with pytest.raises(IntegrityError):
        db.execute(
            _email_events_lite.insert().values(
                event_id="uns_evt_002",  # тот же event_id
                inn="1234567890",
                event_type="clicked",
                event_at=datetime(2026, 5, 25, 12, 1, tzinfo=timezone.utc),
                payload={},
            )
        )
        db.commit()
