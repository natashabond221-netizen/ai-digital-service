"""HunterStats.already_contacted_skipped инкрементится для лидов в работе.

«В работе» = stage != DISCOVERED OR last_outreach_at IS NOT NULL.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine

from backend.agents.hunter.runner import HunterStats, _check_already_contacted
from backend.db.models import Lead, LeadStage
from backend.db.session import Base


@pytest.fixture()
def session_factory(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return Session_


def _insert(session_factory, **kwargs) -> None:
    with session_factory() as db:
        db.add(Lead(
            inn=kwargs["inn"],
            name="N",
            stage=kwargs.get("stage", LeadStage.DISCOVERED),
            is_potential_reseller=False,
            features={},
            enrichment={},
            last_outreach_at=kwargs.get("last_outreach_at"),
            source="hunter:dadata",
        ))
        db.commit()


def test_already_contacted_for_advanced_stage(session_factory):
    _insert(session_factory, inn="1111111111", stage=LeadStage.REPLIED_HOT)
    assert _check_already_contacted("1111111111") is True


def test_already_contacted_when_outreach_sent(session_factory):
    _insert(
        session_factory,
        inn="2222222222",
        stage=LeadStage.DISCOVERED,
        last_outreach_at=datetime(2026, 5, 19, tzinfo=timezone.utc),
    )
    assert _check_already_contacted("2222222222") is True


def test_not_contacted_when_fresh(session_factory):
    _insert(session_factory, inn="3333333333", stage=LeadStage.DISCOVERED)
    assert _check_already_contacted("3333333333") is False


def test_not_contacted_when_missing(session_factory):
    assert _check_already_contacted("9999999999") is False


def test_hunter_stats_has_already_contacted_field():
    s = HunterStats()
    assert s.already_contacted_skipped == 0
    s.already_contacted_skipped += 1
    assert s.already_contacted_skipped == 1
