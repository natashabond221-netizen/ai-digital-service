from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus, Lead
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


@pytest.fixture(autouse=True)
def _isolate():
    # MX всегда ок; rate-bucket сбрасывается между тестами (модульное состояние);
    # _notify_operator замокан (async), чтобы уведомления не дёргали реальную отправку.
    import backend.api.webhooks as wh
    wh._RATE_BUCKET.clear()
    async def _noop(*a, **k):
        return None
    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks._notify_operator", side_effect=_noop):
        yield
    wh._RATE_BUCKET.clear()


def test_branch_b_no_inn_creates_inbound(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={
        "email": "cold@example.ru", "type": "assistant",
        "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        "utm_source": "yandex", "utm_campaign": "test",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_b"
    assert body["computed_roi_rub"] is not None  # посчитан на бэке
    with db_factory() as s:
        rows = s.scalars(select(InboundLead)).all()
        assert len(rows) == 1
        assert rows[0].status == InboundStatus.NEW
        assert rows[0].utm.get("utm_source") == "yandex"
        leads = s.scalars(select(Lead)).all()
        assert leads == []  # в leads ничего


def test_branch_a_valid_inn_creates_lead_briefed_no_email(client, db_factory):
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain(*a, **k): return None
    async def _notify(*a, **k): return None
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain) as p_pain, \
         patch("backend.api.webhooks._notify_branch_a", side_effect=_notify) as p_notify:
        r = client.post("/webhooks/cold-lead", data={
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None
    assert body["lead_inn"] == "7700000000"
    p_pain.assert_called_once()          # pitch сгенерён
    p_notify.assert_called_once()        # оператор уведомлён (Замечание 3б)
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []  # в inbound пусто


def test_branch_a_map_pain_failure_still_returns_roi(client, db_factory):
    # Замечание 3а: падение map_pain не ломает показ ROI посетителю
    async def _resolve(*a, **k): return ("assistant", "62.01")
    async def _audit(*a, **k): return {"status": "accepted", "new_stage": "briefed"}
    async def _pain_boom(*a, **k): raise RuntimeError("LLM down")
    async def _notify(*a, **k): return None
    with patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit), \
         patch("backend.api.webhooks.map_pain", side_effect=_pain_boom), \
         patch("backend.api.webhooks._notify_branch_a", side_effect=_notify):
        r = client.post("/webhooks/cold-lead", data={
            "email": "ceo@firma.ru", "inn": "7700000000", "type": "assistant",
            "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000",
        })
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_branch_a"
    assert body["computed_roi_rub"] is not None  # ROI показан, несмотря на падение pitch


def test_invalid_inn_goes_branch_b_not_400(client, db_factory):
    r = client.post("/webhooks/cold-lead", data={
        "email": "x@example.ru", "inn": "123", "type": "legal",
        "qrl1_docs_per_month": "50", "qrl2_minutes_per_doc": "45", "qrl3_hourly_rate": "1500",
    })
    assert r.status_code == 200
    assert r.json()["status"] == "accepted_branch_b"


def test_no_mx_rejected(client, db_factory):
    with patch("backend.api.webhooks.has_mx_record", return_value=False):
        r = client.post("/webhooks/cold-lead", data={"email": "x@bad.tld"})
    assert r.status_code == 200
    assert r.json()["status"] == "rejected_mx"
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []


def test_dedup_same_email_updates_not_creates(client, db_factory):
    payload = {"email": "dup@example.ru", "type": "assistant",
               "qra1_hours_per_day": "3", "qra2_people": "2", "qra3_salary": "60000"}
    client.post("/webhooks/cold-lead", data=payload)
    payload["qra1_hours_per_day"] = "5"
    r2 = client.post("/webhooks/cold-lead", data=payload)
    assert r2.json()["status"] == "duplicate"
    with db_factory() as s:
        assert len(s.scalars(select(InboundLead)).all()) == 1
