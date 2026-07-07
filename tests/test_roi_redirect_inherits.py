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


def test_audit_tilda_roi_redirect_inherits_orig(client, db_factory):
    """roi_redirect + utm_orig=ai_sdr → источник наследуется как email."""
    inn = "7708000030"
    _seed_lead(db_factory, inn)
    exp, sig = sign(inn, "legal")
    captured: dict = {}

    async def fake_notify(subject, body):
        captured["body"] = body

    with patch("backend.api.webhooks._notify_operator", side_effect=fake_notify):
        r = client.post("/webhooks/audit-tilda", data={
            "inn": inn, "type": "legal", "sig": sig, "exp": str(exp),
            "utm_source": "roi_redirect", "utm_orig": "ai_sdr",
        })

    assert r.status_code == 200
    assert "body" in captured, "notify не был вызван"
    assert "email" in captured["body"].lower()


def test_audit_tilda_roi_redirect_without_orig_falls_back_to_site(client, db_factory):
    """roi_redirect без utm_orig → источник по умолчанию site (Task 1)."""
    inn = "7708000031"
    _seed_lead(db_factory, inn)
    exp, sig = sign(inn, "legal")
    captured: dict = {}

    async def fake_notify(subject, body):
        captured["body"] = body

    with patch("backend.api.webhooks._notify_operator", side_effect=fake_notify):
        r = client.post("/webhooks/audit-tilda", data={
            "inn": inn, "type": "legal", "sig": sig, "exp": str(exp),
            "utm_source": "roi_redirect",
        })

    assert r.status_code == 200
    assert "body" in captured, "notify не был вызван"
    assert "site" in captured["body"].lower()
