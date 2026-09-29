"""Ручки раздела «Конкурсы»: доступ, потолок, 503, приватность программ.

Раздел бесплатный внутри доступа (решение 28.09), поэтому единственное, что
стоит между ним и скриптом-перебором, — проверка доступа и суточный потолок.
Если потолок не работает, перебор упирается в лимиты провайдера, и вместе с
конкурсами встают ПЛАТНЫЕ ручки: генерация песни и портрет по фото.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core.llm_router import LLMChainExhaustedError
from backend.db.models import Base, ContestProgramRow

КОД = "letmein"

БРИФ = {
    "event": "birthday",
    "venue": "banquet_round_tables",
    "guests_count": 20,
    "heroes": "Ольга, 50 лет",
    "facts": ["двадцать лет учитель начальных классов"],
    "count": 3,
}


def _блок(errors: list[str] | None = None) -> dict:
    """Ответ графа: собранный блок программы."""
    return {
        "program": {"event_summary": "Юбилей Ольги", "slots": [],
                    "total_minutes": 0, "warnings": []},
        "errors": errors or [],
        "attempts": 1,
    }


@pytest.fixture()
def client(monkeypatch):
    """TestClient с SQLite in-memory и входом по общему коду."""
    from backend.db import session as sm

    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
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
    with TestClient(app) as c:
        c._session_factory = Session_
        yield c
    app.dependency_overrides.clear()


# --------------------------------------------------------------- доступ

def test_без_доступа_отбивается(client):
    """Посторонний не должен жечь токены и читать чужие брифы."""
    отказы = [
        client.post("/studio/contests", json=БРИФ).status_code,
        client.get("/studio/contests/00000000-0000-0000-0000-000000000000")
        .status_code,
    ]
    assert отказы == [401, 401]


def test_доступ_проверяется_до_разбора_тела(client):
    """Кривое тело без доступа даёт 401, а не 422 с устройством запроса.

    Та же грабля, что на проде 24.09: проверка в теле функции срабатывает
    ПОСЛЕ валидации, и посторонний видит схему запроса.
    """
    r = client.post("/studio/contests", json={"мусор": 1})
    assert r.status_code == 401


# ------------------------------------------------------------- генерация

def test_блок_собирается_и_сохраняется(client):
    """Программа возвращается и ложится в БД — ведущий вернётся к ней позже."""
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        r = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
    assert r.status_code == 200
    out = r.json()
    assert out["program"]["event_summary"] == "Юбилей Ольги"
    assert out["warnings"] == []

    db = client._session_factory()
    try:
        row = db.query(ContestProgramRow).one()
        assert row.event == "birthday"
        assert row.brief["facts"] == ["двадцать лет учитель начальных классов"]
    finally:
        db.close()


def test_претензии_валидатора_не_прячутся(client):
    """Ведущему важнее знать о сомнительном конкурсе, чем гладкий блок.

    Блок с непрошедшими претензиями отдаётся, но пометки видны: провал в
    зале дороже неудобного предупреждения на экране.
    """
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок(["конкурс 2: personal_hook пуст"]))):
        r = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
    assert r.status_code == 200
    assert "personal_hook" in r.json()["warnings"][0]


def test_llm_недоступен_даёт_503(client):
    """Сбой цепочки — не пятисотка, а внятное «попробуйте позже»."""
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(side_effect=LLMChainExhaustedError("content", "all down"))):
        r = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
    assert r.status_code == 503


def test_бриф_с_чужим_поводом_отбивается(client):
    """Повод из справочника: от него зависят запретные темы вечера."""
    r = client.post(f"/studio/contests?invite={КОД}",
                    json={**БРИФ, "event": "похороны"})
    assert r.status_code == 422


def test_перебор_числа_конкурсов_отбивается(client):
    """Больше восьми гости не выдержат — это правило ремесла, не вкус."""
    r = client.post(f"/studio/contests?invite={КОД}", json={**БРИФ, "count": 20})
    assert r.status_code == 422


# ---------------------------------------------------------------- потолок

def test_суточный_потолок_отбивает_перебор(client, monkeypatch):
    """Потолок защищает платные ручки от того, кто гонит конкурсы в цикле."""
    from backend.api import contests as contests_api
    monkeypatch.setattr(contests_api, "DAILY_LIMIT", 1)

    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        первый = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
        второй = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
    assert первый.status_code == 200
    assert второй.status_code == 429


def test_потолок_считается_по_бд_а_не_в_памяти(client, monkeypatch):
    """Счётчик обязан переживать рестарт: в памяти он обнуляется.

    Запись прямо в БД равносильна «сервис перезапустили, а сборки за сутки
    остались» — потолок должен их увидеть.
    """
    from backend.api import contests as contests_api
    monkeypatch.setattr(contests_api, "DAILY_LIMIT", 1)

    db = client._session_factory()
    try:
        db.add(ContestProgramRow(event="wedding", brief={}, program=None,
                                 errors=[]))
        db.commit()
    finally:
        db.close()

    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        r = client.post(f"/studio/contests?invite={КОД}", json=БРИФ)
    assert r.status_code == 429


# -------------------------------------------------------------- чтение

def test_программа_читается_обратно(client):
    """Ведущий открывает программу в зале с телефона — по ссылке."""
    with patch("backend.api.contests.run_contest_graph",
               new=AsyncMock(return_value=_блок())):
        pid = client.post(f"/studio/contests?invite={КОД}",
                          json=БРИФ).json()["program_id"]
    r = client.get(f"/studio/contests/{pid}?invite={КОД}")
    assert r.status_code == 200
    assert r.json()["program"]["event_summary"] == "Юбилей Ольги"


def test_битый_идентификатор_даёт_404(client):
    """Мусор вместо UUID — 404, а не 422 с устройством запроса."""
    r = client.get(f"/studio/contests/не-uuid?invite={КОД}")
    assert r.status_code == 404


def test_чужая_программа_не_отдаётся(client):
    """В брифе имена и факты живых людей — чужой блок читать нельзя."""
    from backend.core import access

    db = client._session_factory()
    try:
        подписчик, _ = access.grant_access(
            db, email="чужой@studio.local", name="Чужой", tariff="host",
            consents={"oferta": True, "pd": True, "cross_border": True})
        row = ContestProgramRow(event="wedding", brief={"facts": ["тайна"]},
                                program={"event_summary": "чужой вечер"},
                                errors=[], subscriber_id=подписчик.id)
        db.add(row)
        db.commit()
        pid = str(row.id)
    finally:
        db.close()

    r = client.get(f"/studio/contests/{pid}?invite={КОД}")
    assert r.status_code == 404
