"""Заявка «узнать о запуске» с лендинга.

Полноценной регистрации ещё нет (ни таблицы users, ни сессий, ни отправки
писем), а лендинг уже выкатывается: платёжная система принимает анкету
только с работающего сайта. Кнопки вели на несуществующий /auth/signup и
отдавали 404 — вместо этого форма собирает имя и почту в inbound_leads,
а доступ Михаил открывает руками.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, InboundLead, InboundStatus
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


def test_заявка_сохраняется(client, db_factory):
    r = client.post(
        "/auth/request",
        json={"name": "Михаил", "email": "user@example.ru"},
    )
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    with db_factory() as s:
        row = s.scalars(select(InboundLead)).one()
        assert row.email == "user@example.ru"
        assert row.name == "Михаил"
        assert row.status is InboundStatus.NEW
        # Источник нужен, чтобы отличать лендинг песни от старой витрины:
        # у них разные продукты и разный разговор при ответе.
        #
        # Ключ ИМЕННО utm_source: вкладка «Входящие холодные» читает его
        # (streamlit_app.py, source_badge). При ключе "source" заявка
        # молча показывалась как «🌐 Витрина» — отличить со Studio она
        # или с сайта было нельзя.
        assert row.utm["utm_source"] == "landing_studio"


def test_почта_нормализуется(client, db_factory):
    client.post(
        "/auth/request",
        json={"name": " Михаил ", "email": "  User@Example.RU "},
    )
    with db_factory() as s:
        row = s.scalars(select(InboundLead)).one()
        assert row.email == "user@example.ru"
        assert row.name == "Михаил"


def test_повторная_заявка_не_плодит_строк(client, db_factory):
    """Человек жмёт кнопку дважды — в списке он должен остаться один."""
    client.post("/auth/request", json={"name": "Михаил", "email": "u@example.ru"})
    r = client.post("/auth/request", json={"name": "Михаил", "email": "u@example.ru"})
    assert r.status_code == 200
    with db_factory() as s:
        assert len(s.scalars(select(InboundLead)).all()) == 1


def test_кривая_почта_отбивается(client, db_factory):
    r = client.post("/auth/request", json={"name": "Михаил", "email": "не-почта"})
    assert r.status_code == 422
    with db_factory() as s:
        assert s.scalars(select(InboundLead)).all() == []


def test_пустое_имя_отбивается(client):
    r = client.post("/auth/request", json={"name": "   ", "email": "u@example.ru"})
    assert r.status_code == 422
