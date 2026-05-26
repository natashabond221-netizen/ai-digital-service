"""API /hunter/* — endpoints для UI."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import HunterJob, Region
from backend.db.session import Base
from backend.main import app


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as session_module

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    with Session_() as db:
        db.add(Region(kladr_id="5900000000000", name="Пермский край", federal_district="ПФО"))
        db.add(Region(kladr_id="7700000000000", name="Москва", federal_district="ЦФО"))
        db.commit()
    return TestClient(app), Session_


def test_get_regions_returns_seed(client):
    c, _ = client
    r = c.get("/hunter/regions")
    assert r.status_code == 200
    items = r.json()
    assert any(i["kladr_id"] == "5900000000000" for i in items)
    assert any(i["name"] == "Москва" for i in items)


def test_get_niche_presets(client):
    c, _ = client
    r = c.get("/hunter/niche-presets")
    assert r.status_code == 200
    items = r.json()
    keys = {i["key"] for i in items}
    assert {"auto_service", "furniture", "legal", "wholesale", "manufacturing"} <= keys


def test_post_run_validates_count_cap(client):
    c, _ = client
    r = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 5000,
    })
    assert r.status_code == 422


def test_post_run_validates_empty_okveds(client):
    c, _ = client
    r = c.post("/hunter/run", json={
        "okveds": [],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r.status_code == 422


def test_post_run_returns_conflict_if_running_exists(client, monkeypatch):
    c, Session_ = client
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    r1 = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r1.status_code == 202
    job_id = uuid.UUID(r1.json()["job_id"])
    with Session_() as db:
        job = db.get(HunterJob, job_id)
        job.status = "running"
        db.commit()
    r2 = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    assert r2.status_code == 409


def test_get_job_by_id(client, monkeypatch):
    c, Session_ = client
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    r = c.post("/hunter/run", json={
        "okveds": ["69.10"],
        "region_kladr": "5900000000000",
        "count_per_okved": 10,
    })
    job_id = r.json()["job_id"]
    j = c.get(f"/hunter/jobs/{job_id}")
    assert j.status_code == 200
    data = j.json()
    assert data["id"] == job_id
    assert data["status"] in ("running", "done", "failed")
    assert data["params"]["okveds"] == ["69.10"]


def test_get_job_404(client):
    c, _ = client
    r = c.get(f"/hunter/jobs/{uuid.uuid4()}")
    assert r.status_code == 404


def test_list_jobs(client, monkeypatch):
    c, _ = client
    monkeypatch.setattr("backend.api.hunter.run_hunter_job", lambda *a, **kw: None)
    c.post("/hunter/run", json={
        "okveds": ["69.10"], "region_kladr": "5900000000000", "count_per_okved": 10,
    })
    r = c.get("/hunter/jobs?limit=5")
    assert r.status_code == 200
    assert len(r.json()) >= 1
