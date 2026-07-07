from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead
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
    import backend.api.webhooks as wh
    wh._RATE_BUCKET.clear()
    with patch("backend.api.webhooks.has_mx_record", return_value=True):
        yield
    wh._RATE_BUCKET.clear()


def test_audit_site_no_inn_notify_and_inbound_get_source(client, db_factory):
    captured = {}

    async def fake_notify(subject, body):
        captured["subject"] = subject
        captured["body"] = body

    with patch("backend.api.webhooks._notify_operator", side_effect=fake_notify):
        r = client.post("/webhooks/audit-site", data={
            "email": "x@gmail.com", "type": "legal", "utm_source": "tiktok",
            "ql1_docs_per_month": "50", "ql2_hours": "8",
        })
    assert r.status_code == 200
    assert "tiktok" in captured["body"]
    with db_factory() as s:
        rows = s.scalars(select(InboundLead)).all()
        assert len(rows) == 1
        assert rows[0].utm.get("utm_source") == "tiktok"
