"""Вход по ссылке из письма: ручка /auth/enter и cookie сессии."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core import access
from backend.db.models import Base


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.main import app
    from backend.api import leads as leads_api

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[leads_api.get_db] = _db
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


CONSENTS = {"oferta": True, "pd": True, "cross_border": True}


def _grant(client, email="a@b.ru"):
    db = client._session_factory()
    try:
        _, token = access.grant_access(db, email=email, name="Иван",
                                       tariff="bundle", consents=CONSENTS)
        return token
    finally:
        db.close()


def test_переход_по_ссылке_ставит_cookie(client):
    """Человек нажал ссылку в письме — и он внутри."""
    token = _grant(client)
    r = client.get(f"/auth/enter?token={token}", follow_redirects=False)

    assert r.status_code in (302, 303, 307), "перекидывает в студию"
    assert "studio_session" in r.cookies, "сессия выдана"


def test_повторный_переход_отбивается(client):
    """Ссылку переслали в чат — второй раз не сработает."""
    token = _grant(client)
    client.get(f"/auth/enter?token={token}", follow_redirects=False)

    r = client.get(f"/auth/enter?token={token}", follow_redirects=False)
    assert r.status_code == 403


def test_выдуманный_токен_отбивается(client):
    """Подбор наугад ничего не даёт."""
    r = client.get("/auth/enter?token=чепуха", follow_redirects=False)
    assert r.status_code == 403


def test_кто_я_отвечает_по_сессии(client):
    """Фронт должен уметь спросить, кто вошёл."""
    token = _grant(client)
    client.get(f"/auth/enter?token={token}", follow_redirects=False)

    r = client.get("/auth/me")
    assert r.status_code == 200
    body = r.json()
    assert body["email"] == "a@b.ru"
    assert body["songs_limit"] == 1, "тариф bundle: песня и клип"
    assert body["clips_limit"] == 1


def test_кто_я_без_сессии_отбивается(client):
    """Без cookie — не пускать."""
    r = client.get("/auth/me")
    assert r.status_code == 401
