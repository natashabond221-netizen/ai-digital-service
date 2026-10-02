"""Конкурсы — только тарифам ведущих (`host`) и владельца (`owner`).

Прод 02.10.2026: купивший песню за 490 ₽ видел и запускал конкурсы —
ручки проверяли лишь «есть оплаченная сессия». Решение Михаила 02.10:
конкурсы входят только в пакет для ведущих, без «попробовать».
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, Subscriber
from tests.conftest import впустить

PID = "00000000-0000-0000-0000-000000000000"

БРИФ = {
    "event": "birthday",
    "venue": "banquet_round_tables",
    "guests_count": 20,
    "heroes": "Ольга, 50 лет",
    "facts": ["двадцать лет учитель начальных классов"],
    "count": 3,
}

# Все ручки раздела: (метод, путь). Тело пустое — отказ по тарифу обязан
# случиться до разбора тела, как и отказ по входу.
РУЧКИ = [
    ("post", "/studio/contests"),
    ("post", "/studio/contests/ask"),
    ("get", f"/studio/contests/{PID}"),
    ("get", f"/studio/contests/{PID}/pdf"),
    ("post", f"/studio/contests/{PID}/toasts"),
]


def _блок() -> dict:
    return {"program": {"event_summary": "Юбилей Ольги", "slots": [],
                        "total_minutes": 0, "warnings": []},
            "errors": [], "attempts": 1}


@pytest.fixture()
def factory(monkeypatch):
    """Фабрика сессий SQLite in-memory, подменённая в ручках раздела."""
    from backend.db import session as sm

    monkeypatch.delenv("CLIP_INVITE_CODE", raising=False)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)

    from backend.api import contests as contests_api, studio as studio_api
    from backend.main import app

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[studio_api.get_db] = _db
    app.dependency_overrides[contests_api.get_db] = _db
    yield Session_
    app.dependency_overrides.clear()


def _client(factory, tariff: str | None) -> TestClient:
    from backend.main import app
    client = TestClient(app)
    return client if tariff is None else впустить(client, factory, tariff)


def _call(client: TestClient, method: str, path: str):
    if method == "get":
        return client.get(path)
    return client.post(path, json={})


@pytest.mark.parametrize("tariff", ["song", "clip", "bundle"])
@pytest.mark.parametrize("method,path", РУЧКИ)
def test_чужой_тариф_получает_403(factory, tariff, method, path):
    """Покупатель песни, клипа или связки в конкурсы не попадает."""
    r = _call(_client(factory, tariff), method, path)
    assert r.status_code == 403
    assert "ведущих" in r.json()["detail"]


@pytest.mark.parametrize("method,path", РУЧКИ)
def test_без_входа_401(factory, method, path):
    """Без сессии — 401, как и раньше."""
    assert _call(_client(factory, None), method, path).status_code == 401


@pytest.mark.parametrize("tariff", ["host", "owner"])
def test_ведущий_и_владелец_собирают_блок(factory, tariff):
    """Пакет ведущего и доступ владельца конкурсы открывают."""
    client = _client(factory, tariff)
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        r = client.post("/studio/contests", json=БРИФ)
    assert r.status_code == 200, r.text


def test_истёкший_пакет_ведущего_получает_403(factory):
    """Пакет ведущего месячный: кончился срок — конкурсы закрыты."""
    client = _client(factory, "host")
    s = factory()
    sub = s.query(Subscriber).filter_by(tariff="host").one()
    sub.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    s.commit()
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        r = client.post("/studio/contests", json=БРИФ)
    assert r.status_code == 403
