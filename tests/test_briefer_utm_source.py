from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.briefer import runner
from backend.db.models import Base, Lead, LeadStage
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


def _seed_lead(db, inn="7708000000"):
    lead = Lead(
        inn=inn,
        name="Тест",
        stage=LeadStage.ENRICHED,
        source="test",
        enrichment={},
    )
    db.add(lead)
    db.commit()
    return lead


def test_audit_submission_records_utm_source(db_factory):
    with db_factory() as db:
        _seed_lead(db)
        asyncio.run(
            runner.process_audit_async(
                db=db,
                inn="7708000000",
                raw_answers={"ql1_docs_per_month": "50", "ql2_hours": "8"},
                submitted_at="2026-07-06T10:00:00+00:00",
                niche_type="legal",
                utm_source="email",
            )
        )
        lead = db.get(Lead, "7708000000")
        subs = lead.enrichment["audit_submissions"]
        assert subs[-1]["utm_source"] == "email"


def test_audit_submission_utm_source_defaults_none(db_factory):
    with db_factory() as db:
        _seed_lead(db, inn="7708000001")
        asyncio.run(
            runner.process_audit_async(
                db=db,
                inn="7708000001",
                raw_answers={"ql1_docs_per_month": "50", "ql2_hours": "8"},
                submitted_at="2026-07-06T10:00:00+00:00",
                niche_type="legal",
            )
        )
        lead = db.get(Lead, "7708000001")
        assert lead.enrichment["audit_submissions"][-1].get("utm_source") is None


def test_process_audit_sync_records_utm_source(db_factory):
    """process_audit (sync-путь) тоже должен сохранять utm_source.

    lead.email не задан в _seed_lead → _send_briefer_email вернёт
    status=skipped/reason=no_email без реальной сетевой отправки, поэтому
    мокать канал не требуется.
    """
    with db_factory() as db:
        _seed_lead(db, inn="7708000002")
        result = runner.process_audit(
            db=db,
            inn="7708000002",
            raw_answers={"ql1_docs_per_month": "50", "ql2_hours": "8"},
            submitted_at="2026-07-06T10:00:00+00:00",
            niche_type="legal",
            utm_source="tiktok",
        )
        assert result["status"] == "accepted"
        lead = db.get(Lead, "7708000002")
        assert lead.enrichment["audit_submissions"][-1]["utm_source"] == "tiktok"
