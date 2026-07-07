from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.core.audit_signing import sign
from backend.core.settings import settings
from backend.db.models import Base, Lead, LeadStage
from backend.main import app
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


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    with patch.object(settings, "audit_hmac_secret", "testsecret"):
        yield TestClient(app)
    app.dependency_overrides.clear()


def _seed_lead(db_factory, inn: str) -> None:
    with db_factory() as s:
        s.add(Lead(inn=inn, name="Т", stage=LeadStage.ENRICHED, source="t", enrichment={}))
        s.commit()


def test_audit_tilda_notifies_with_source(client, db_factory):
    inn = "7708000010"
    _seed_lead(db_factory, inn)
    exp, sig = sign(inn, "legal")
    captured: dict = {}

    async def fake_notify(subject, body):
        captured["subject"] = subject
        captured["body"] = body

    async def fake_process_audit_async(*, db, inn, raw_answers, submitted_at=None,
                                        niche_type=None, utm_source=None):
        captured["utm_source"] = utm_source
        return {"status": "accepted", "inn": inn, "new_stage": "briefed", "briefing": None}

    with patch("backend.api.webhooks._notify_operator", side_effect=fake_notify), \
         patch("backend.api.webhooks.process_audit_async", side_effect=fake_process_audit_async):
        r = client.post("/webhooks/audit-tilda", data={
            "inn": inn, "type": "legal", "sig": sig, "exp": str(exp),
            "utm_source": "instagram",
        })

    assert r.status_code == 200
    assert "body" in captured, "notify не был вызван"
    assert "instagram" in captured["body"].lower()
    assert captured["utm_source"] == "instagram"


def test_roi_tilda_notifies_with_source(client, db_factory):
    inn = "7708000020"
    _seed_lead(db_factory, inn)
    exp, sig = sign(inn, "legal")
    captured: dict = {}

    async def fake_notify(subject, body):
        captured["subject"] = subject
        captured["body"] = body

    with patch("backend.api.webhooks._notify_operator", side_effect=fake_notify):
        r = client.post("/webhooks/roi-tilda", data={
            "inn": inn, "type": "legal", "sig": sig, "exp": str(exp),
            "utm_source": "vk", "wants_meeting": "1",
        })

    assert r.status_code == 200
    assert "body" in captured, "notify не был вызван"
    assert "vk" in captured["body"].lower()
