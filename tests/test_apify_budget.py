"""Task 3 spec §5.6-5.7 — dnevnoy limit trat i TTL protiv povtornoy oplaty.

Limita ne sushchestvovalo ni dlya odnogo istochnika v proekte (audit B3) —
pishem s nulya. Khranilishche — agregat po BD, chtoby perezhit' restart
konteynera (run_hunter_job krutitsya v BackgroundTasks).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.hunter import apify_budget
from backend.db.models import HunterJob, Lead, LeadStage
from backend.db.session import Base


@pytest.fixture()
def db(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session_ = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return Session_


def _job(Session_, charged: float, hours_ago: float) -> None:
    with Session_() as s:
        s.add(HunterJob(
            id=uuid.uuid4(),
            status="done",
            params={},
            stats={"apify_charged_usd": charged},
            started_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
            last_seen_at=datetime.now(timezone.utc) - timedelta(hours=hours_ago),
        ))
        s.commit()


# ---------------------------------------------------------------- daily spend

def test_spent_last_24h_empty_is_zero(db):
    assert apify_budget.spent_last_24h() == 0.0


def test_spent_last_24h_sums_recent_jobs(db):
    _job(db, 0.10, hours_ago=1)
    _job(db, 0.25, hours_ago=5)
    assert apify_budget.spent_last_24h() == pytest.approx(0.35)


def test_spent_last_24h_ignores_older_than_day(db):
    _job(db, 0.10, hours_ago=1)
    _job(db, 5.00, hours_ago=48)
    assert apify_budget.spent_last_24h() == pytest.approx(0.10)


def test_spent_last_24h_tolerates_jobs_without_apify_key(db):
    with db() as s:
        s.add(HunterJob(id=uuid.uuid4(), status="done", params={},
                        stats={"fetched": 10}))
        s.commit()
    assert apify_budget.spent_last_24h() == 0.0


def test_spent_last_24h_fail_soft_on_db_error(monkeypatch):
    """BD nedostupna -> 0.0, a ne isklyuchenie naruzhu."""
    from backend.db import session as session_module

    def _boom():
        raise RuntimeError("db down")

    monkeypatch.setattr(session_module, "SessionLocal", _boom)
    assert apify_budget.spent_last_24h() == 0.0


# ---------------------------------------------------------------- budget gate

def test_budget_allows_when_under_limit(db, monkeypatch):
    monkeypatch.setattr(apify_budget.settings, "apify_daily_budget_usd", 1.00)
    _job(db, 0.20, hours_ago=1)
    guard = apify_budget.BudgetGuard()
    assert guard.can_spend() is True


def test_budget_blocks_when_exhausted(db, monkeypatch):
    monkeypatch.setattr(apify_budget.settings, "apify_daily_budget_usd", 0.30)
    _job(db, 0.35, hours_ago=1)
    guard = apify_budget.BudgetGuard()
    assert guard.can_spend() is False


def test_budget_counts_current_run_locally(db, monkeypatch):
    """V predelakh odnogo progona limit schitaetsya po lokal'nomu schetchiku:
    agregat po BD vidit tol'ko sflashennye progony."""
    monkeypatch.setattr(apify_budget.settings, "apify_daily_budget_usd", 0.30)
    guard = apify_budget.BudgetGuard()
    assert guard.can_spend() is True
    guard.add_spend(0.31)
    assert guard.can_spend() is False


def test_budget_guard_reads_db_once(db, monkeypatch):
    """Agregat chitaetsya na starte progona, a ne na kazhdyy batch."""
    monkeypatch.setattr(apify_budget.settings, "apify_daily_budget_usd", 1.0)
    calls = {"n": 0}

    def _counted():
        calls["n"] += 1
        return 0.0

    monkeypatch.setattr(apify_budget, "spent_last_24h", _counted)
    guard = apify_budget.BudgetGuard()
    guard.can_spend()
    guard.can_spend()
    assert calls["n"] == 1


# ---------------------------------------------------------------- TTL

def _lead_with_apify(Session_, inn: str, fetched_at: datetime) -> None:
    with Session_() as s:
        s.add(Lead(
            inn=inn,
            name="ООО Тест",
            stage=LeadStage.DROPPED,
            is_potential_reseller=False,
            features={},
            enrichment={"contact_search": {"sources_results": {
                "apify_2gis": {"fetched_at": fetched_at.isoformat()}
            }}},
            source="hunter:dadata",
        ))
        s.commit()


def test_ttl_skips_recently_checked_lead(db, monkeypatch):
    monkeypatch.setattr(apify_budget.settings, "apify_recheck_ttl_days", 30)
    _lead_with_apify(db, "5902000001", datetime.now(timezone.utc) - timedelta(days=3))
    assert apify_budget.is_within_recheck_ttl("5902000001") is True


def test_ttl_allows_stale_lead(db, monkeypatch):
    monkeypatch.setattr(apify_budget.settings, "apify_recheck_ttl_days", 30)
    _lead_with_apify(db, "5902000002", datetime.now(timezone.utc) - timedelta(days=45))
    assert apify_budget.is_within_recheck_ttl("5902000002") is False


def test_ttl_allows_unknown_lead(db):
    assert apify_budget.is_within_recheck_ttl("0000000000") is False


def test_ttl_allows_lead_without_apify_block(db):
    with db() as s:
        s.add(Lead(inn="5902000003", name="ООО Без апифай", stage=LeadStage.DISCOVERED,
                   is_potential_reseller=False, features={}, enrichment={},
                   source="hunter:dadata"))
        s.commit()
    assert apify_budget.is_within_recheck_ttl("5902000003") is False


def test_ttl_fail_soft_on_broken_timestamp(db, monkeypatch):
    monkeypatch.setattr(apify_budget.settings, "apify_recheck_ttl_days", 30)
    _lead_with_apify(db, "5902000004", datetime.now(timezone.utc))
    with db() as s:
        lead = s.get(Lead, "5902000004")
        lead.enrichment = {"contact_search": {"sources_results": {
            "apify_2gis": {"fetched_at": "не-дата"}}}}
        s.commit()
    assert apify_budget.is_within_recheck_ttl("5902000004") is False
