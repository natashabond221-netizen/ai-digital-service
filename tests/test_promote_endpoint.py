"""Tests for POST /leads/{inn}/promote endpoint.

Promote выводит лид из карантина LOW_CONTACT_QUALITY в DISCOVERED или
REJECTED_BY_ICP. Опционально меняет email на выбранный из кандидатов
enrichment.contact_search.email_classified.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, Lead, LeadStage
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def client(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with SessionLocal() as s:
            yield s

    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app), SessionLocal
    app.dependency_overrides.clear()


def _make_lead(session_factory, inn: str, stage: LeadStage, email: str | None = None, enrichment: dict | None = None) -> None:
    with session_factory() as s:
        s.add(Lead(
            inn=inn,
            name=f"Тест ООО {inn}",
            stage=stage,
            email=email,
            enrichment=enrichment or {},
        ))
        s.commit()


def test_promote_rejects_non_quarantine_lead(client):
    """Лид не в LOW_CONTACT_QUALITY → 409."""
    c, Session_ = client
    _make_lead(Session_, "1000000001", LeadStage.DISCOVERED, email="info@firm.ru")

    r = c.post("/leads/1000000001/promote", json={"to_stage": "discovered"})
    assert r.status_code == 409


def test_promote_quarantine_to_discovered(client):
    """Лид в LOW_CONTACT_QUALITY → promote discovered → 200, stage обновился."""
    c, Session_ = client
    _make_lead(Session_, "1000000002", LeadStage.LOW_CONTACT_QUALITY, email="info@firm.ru")

    r = c.post("/leads/1000000002/promote", json={"to_stage": "discovered"})
    assert r.status_code == 200
    assert r.json()["stage"] == "discovered"

    with Session_() as s:
        lead = s.get(Lead, "1000000002")
        assert lead.stage == LeadStage.DISCOVERED
        promotions = lead.enrichment["promotions"]
        assert len(promotions) == 1
        assert promotions[0]["to_stage"] == "discovered"
        assert promotions[0]["chosen_email"] is None


def test_promote_quarantine_to_rejected(client):
    """Лид в LOW_CONTACT_QUALITY → promote rejected_by_icp → 200, stage обновился."""
    c, Session_ = client
    _make_lead(Session_, "1000000006", LeadStage.LOW_CONTACT_QUALITY, email="info@firm.ru")

    r = c.post("/leads/1000000006/promote", json={"to_stage": "rejected_by_icp"})
    assert r.status_code == 200
    assert r.json()["stage"] == "rejected_by_icp"

    with Session_() as s:
        lead = s.get(Lead, "1000000006")
        assert lead.stage == LeadStage.REJECTED_BY_ICP


def test_promote_invalid_to_stage(client):
    """Недопустимый to_stage (не discovered и не rejected_by_icp) → 400."""
    c, Session_ = client
    _make_lead(Session_, "1000000003", LeadStage.LOW_CONTACT_QUALITY, email="info@firm.ru")

    r = c.post("/leads/1000000003/promote", json={"to_stage": "enriched"})
    assert r.status_code == 400


def test_promote_missing_lead(client):
    """Несуществующий ИНН → 404."""
    c, _ = client
    r = c.post("/leads/9999999999/promote", json={"to_stage": "discovered"})
    assert r.status_code == 404


def test_promote_change_email_validates_candidate(client):
    """chosen_email из кандидатов → email меняется; незнакомый email → 400."""
    c, Session_ = client
    enrichment = {
        "contact_search": {
            "email_classified": {
                "personal": ["ivanov@x.ru"],
                "role_cold": ["info@x.ru"],
            }
        }
    }
    _make_lead(
        Session_, "1000000004",
        LeadStage.LOW_CONTACT_QUALITY,
        email="info@x.ru",
        enrichment=enrichment,
    )

    # Валидный кандидат → 200, email поменялся
    r = c.post("/leads/1000000004/promote", json={
        "to_stage": "discovered",
        "chosen_email": "ivanov@x.ru",
    })
    assert r.status_code == 200
    assert r.json()["email"] == "ivanov@x.ru"

    # Незнакомый email → нужен новый лид (предыдущий уже в DISCOVERED)
    _make_lead(Session_, "1000000005", LeadStage.LOW_CONTACT_QUALITY, email="info@x.ru", enrichment=enrichment)
    r2 = c.post("/leads/1000000005/promote", json={
        "to_stage": "discovered",
        "chosen_email": "notfound@x.ru",
    })
    assert r2.status_code == 400
