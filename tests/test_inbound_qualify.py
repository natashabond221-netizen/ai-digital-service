from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus, Lead, LeadStage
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
    yield TestClient(app)
    app.dependency_overrides.clear()


def _seed_inbound(db_factory, email="cold@example.ru"):
    with db_factory() as s:
        row = InboundLead(email=email, name="Холодный", roi_answers={"qra1_hours_per_day": "3"})
        s.add(row)
        s.commit()
        s.refresh(row)
        return str(row.id)


def test_qualify_happy_path_creates_briefed_lead(client, db_factory):
    iid = _seed_inbound(db_factory)
    async def _resolve(*a, **k): return ("legal", "69.10")
    async def _a(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _p(*a, **k): return None
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.inbound.process_audit_async", side_effect=_a), \
         patch("backend.api.inbound.map_pain", side_effect=_p):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "qualified"
    assert body["lead_inn"] == "7700000000"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead is not None
        assert lead.stage == LeadStage.BRIEFED
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED
        assert inb.qualified_lead_inn == "7700000000"


def test_qualify_atomic_when_map_pain_fails(client, db_factory):
    # Блокер 2: падение LLM ПОСЛЕ фиксации не откатывает перенос.
    iid = _seed_inbound(db_factory)
    async def _resolve(*a, **k): return ("legal", "69.10")
    async def _a(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _boom(*a, **k): raise RuntimeError("LLM down")
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.inbound.process_audit_async", side_effect=_a), \
         patch("backend.api.inbound.map_pain", side_effect=_boom):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    assert r.status_code == 200
    assert r.json()["status"] == "qualified"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead is not None              # лид перенесён
        assert lead.stage == LeadStage.BRIEFED
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED   # статус зафиксирован атомарно
        assert inb.qualified_lead_inn == "7700000000"


def test_qualify_collision_does_not_rollback_stage(client, db_factory):
    iid = _seed_inbound(db_factory)
    with db_factory() as s:
        s.add(Lead(inn="7700000000", name="Уже есть", stage=LeadStage.REPLIED_HOT))
        s.commit()
    async def _resolve(*a, **k): return ("legal", "69.10")
    with patch("backend.api.inbound.resolve_niche_by_inn", side_effect=_resolve):
        r = client.post(f"/inbound/{iid}/qualify", json={"inn": "7700000000"})
    body = r.json()
    assert body["status"] == "collision"
    assert body["existing_stage"] == "replied_hot"
    with db_factory() as s:
        lead = s.get(Lead, "7700000000")
        assert lead.stage == LeadStage.REPLIED_HOT  # стадия НЕ откатана
        inb = s.scalars(select(InboundLead)).first()
        assert inb.status == InboundStatus.QUALIFIED


def test_list_inbound_returns_new_only(client, db_factory):
    _seed_inbound(db_factory, "a@example.ru")
    r = client.get("/inbound")
    assert r.status_code == 200
    assert len(r.json()["items"]) == 1
