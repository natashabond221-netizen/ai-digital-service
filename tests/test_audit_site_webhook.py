from __future__ import annotations
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def client():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _override():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = _override
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _isolate():
    # rate-bucket сбрасывается между тестами (модульное состояние)
    import backend.api.webhooks as wh
    wh._RATE_BUCKET.clear()
    yield
    wh._RATE_BUCKET.clear()


def test_probe_returns_200(client):
    r = client.post("/webhooks/audit-site", data={"test": "test"})
    assert r.status_code == 200
    assert r.json()["status"] == "probe_ok"


def test_missing_email_400(client):
    r = client.post("/webhooks/audit-site", data={"type": "legal", "qa1": "x"})
    assert r.status_code == 400


def test_no_inn_creates_inbound(client):
    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()):
        r = client.post("/webhooks/audit-site",
                        data={"email": "lead@realmail.ru", "type": "legal",
                              "ql1_docs_per_month": "60"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_inbound"
    assert body["inbound_id"]


def test_rejected_mx(client):
    with patch("backend.api.webhooks.has_mx_record", return_value=False), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()):
        r = client.post("/webhooks/audit-site",
                        data={"email": "x@nodomain.zzz", "type": "legal"})
    assert r.json()["status"] == "rejected_mx"


def test_inn_but_lead_not_found_saves_to_inbound(client):
    """C1 (финал-ревью): ИНН передан, но лида в leads нет —
    process_audit_async вернёт lead_not_found и ничего не сохранит.
    Эндпоинт обязан положить ответы в inbound_leads, а не молчать и не
    врать «лид в leads»."""
    async def _resolve(*a, **k):
        return ("legal", "69.10")

    async def _audit_not_found(*a, **k):
        return {"status": "lead_not_found", "inn": k.get("inn"), "new_stage": None, "briefing": None}

    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit_not_found), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()) as notify:
        r = client.post("/webhooks/audit-site",
                        data={"email": "cold@realmail.ru", "inn": "7704000000",
                              "type": "legal", "ql1_docs_per_month": "60"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_inbound"
    assert body["inbound_id"]
    notify.assert_called_once()
    # уведомление должно быть честным — упоминать, что ИНН ещё не в базе
    notify_body = notify.call_args.args[1] if len(notify.call_args.args) > 1 else str(notify.call_args)
    assert "не в базе" in notify_body


def test_inn_and_lead_found_accepted_inn(client):
    """ИНН передан и лид ЕСТЬ в leads (process_audit_async вернул accepted) →
    штатный путь accepted_inn, ничего в inbound не создаётся."""
    async def _resolve(*a, **k):
        return ("legal", "69.10")

    async def _audit_ok(*a, **k):
        return {"status": "accepted", "inn": k.get("inn"), "new_stage": "briefed", "briefing": {}}

    with patch("backend.api.webhooks.has_mx_record", return_value=True), \
         patch("backend.api.webhooks.resolve_niche_by_inn", side_effect=_resolve), \
         patch("backend.api.webhooks.process_audit_async", side_effect=_audit_ok), \
         patch("backend.api.webhooks._notify_operator", new=AsyncMock()) as notify:
        r = client.post("/webhooks/audit-site",
                        data={"email": "known@realmail.ru", "inn": "7704000001",
                              "type": "legal", "ql1_docs_per_month": "60"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "accepted_inn"
    assert body["lead_inn"] == "7704000001"
    assert body["inbound_id"] is None
    notify.assert_called_once()
