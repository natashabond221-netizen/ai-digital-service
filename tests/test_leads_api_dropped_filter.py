"""Task 4 spec §6.4 — Inbox ne dolzhen zabivat'sya poteryannymi lidami.

`GET /leads` bez fil'tra po stadii vozvrashchal VSE stadii. S resheniem 9.4
(sokhranyaem DROPPED) eto +sotni zapisey za progon v spiske «(lyubaya)».
DROPPED skryvaem po umolchaniyu, pokazyvaem tol'ko po yavnomu stage=dropped.
PHONE_ONLY — naoborot, rabochiy lid: viden vsegda.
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


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded(db_factory):
    with db_factory() as s:
        for inn, stage in (
            ("1000000001", LeadStage.DISCOVERED),
            ("1000000002", LeadStage.DROPPED),
            ("1000000003", LeadStage.PHONE_ONLY),
        ):
            s.add(Lead(inn=inn, name=f"ООО {inn}", stage=stage,
                       is_potential_reseller=False, features={}, enrichment={},
                       source="hunter:dadata"))
        s.commit()
    return db_factory


def _inns(payload) -> set[str]:
    return {it["inn"] for it in payload["items"]}


def test_default_listing_hides_dropped(client, seeded):
    r = client.get("/leads")
    assert r.status_code == 200
    assert "1000000002" not in _inns(r.json())


def test_default_listing_shows_phone_only(client, seeded):
    """PHONE_ONLY — rabochiy lid pod obzvon, pryatat' ego nel'zya."""
    r = client.get("/leads")
    assert "1000000003" in _inns(r.json())


def test_explicit_dropped_filter_shows_dropped(client, seeded):
    r = client.get("/leads", params={"stage": "dropped"})
    assert r.status_code == 200
    assert _inns(r.json()) == {"1000000002"}


def test_total_matches_visible_items(client, seeded):
    """total ne dolzhen schitat' skrytye dropped — inache paginatsiya vryot."""
    body = client.get("/leads").json()
    assert body["total"] == len(body["items"]) == 2
