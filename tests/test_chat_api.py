from __future__ import annotations

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, ChatMessage, ChatSession, InboundLead
from backend.main import app
from tests.conftest import register_sqlite_json_merge


# ---------------------------------------------------------------------------
# Task 5 — model sanity
# ---------------------------------------------------------------------------

def test_chat_models_tablenames():
    assert ChatSession.__tablename__ == "chat_sessions"
    assert ChatMessage.__tablename__ == "chat_messages"


# ---------------------------------------------------------------------------
# Fixtures (mirroring tests/test_cold_lead_webhook.py pattern)
# ---------------------------------------------------------------------------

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
    """Мокаем _notify_operator, чтобы уведомления не дёргали реальную отправку."""
    async def _noop(*a, **k):
        return None
    with patch("backend.api.webhooks._notify_operator", side_effect=_noop), \
         patch("backend.api.chat._notify_operator", side_effect=_noop):
        yield


# ---------------------------------------------------------------------------
# Task 10 — /chat/register
# ---------------------------------------------------------------------------

def test_register_creates_lead_and_session(client):
    resp = client.post("/chat/register", json={"name": "Иван", "email": "ivan@example.com"})
    assert resp.status_code == 200
    data = resp.json()
    assert "session_id" in data
    assert data["greeting"]


def test_register_requires_email_or_phone(client):
    resp = client.post("/chat/register", json={"name": "Без контакта"})
    assert resp.status_code == 422


def test_register_reuses_existing_lead_memory_b(client, db_factory):
    """Второй /register с тем же email переиспользует InboundLead (память B)."""
    resp1 = client.post("/chat/register", json={"name": "Анна", "email": "anna@example.com"})
    resp2 = client.post("/chat/register", json={"name": "Анна", "email": "anna@example.com"})
    assert resp1.status_code == 200
    assert resp2.status_code == 200
    # Должен быть ровно один InboundLead
    with db_factory() as s:
        leads = s.scalars(select(InboundLead)).all()
        assert len(leads) == 1
    # Но две разные сессии
    sid1 = resp1.json()["session_id"]
    sid2 = resp2.json()["session_id"]
    assert sid1 != sid2


def test_register_reuses_lead_by_phone_memory_b(client, db_factory):
    """Второй /register с тем же phone (без email) переиспользует InboundLead (память B)."""
    resp1 = client.post("/chat/register", json={"name": "Олег", "phone": "+79001234567"})
    resp2 = client.post("/chat/register", json={"name": "Олег", "phone": "+79001234567"})
    assert resp1.status_code == 200
    assert resp2.status_code == 200
    # Должен быть ровно один InboundLead
    with db_factory() as s:
        leads = s.scalars(select(InboundLead)).all()
        assert len(leads) == 1
    # Обе сессии ссылаются на один lead_id
    import uuid
    sid1 = resp1.json()["session_id"]
    sid2 = resp2.json()["session_id"]
    assert sid1 != sid2
    with db_factory() as s:
        sess1 = s.get(ChatSession, uuid.UUID(sid1))
        sess2 = s.get(ChatSession, uuid.UUID(sid2))
        assert sess1.lead_id == sess2.lead_id


# ---------------------------------------------------------------------------
# Task 10 — /chat/message
# ---------------------------------------------------------------------------

def test_message_returns_reply(client, monkeypatch):
    reg = client.post("/chat/register", json={"name": "Анна", "email": "anna@example.com"}).json()

    async def _fake_run_turn(**kw):
        return {"reply": "Авто-Бухгалтер собирает первичку.", "intent": "product", "is_hot_lead": False}

    monkeypatch.setattr("backend.api.chat.run_turn", _fake_run_turn)

    resp = client.post("/chat/message", json={"session_id": reg["session_id"], "text": "что по бухгалтерии?"})
    assert resp.status_code == 200
    assert "Авто-Бухгалтер" in resp.json()["reply"]


def test_message_unknown_session_returns_404(client, monkeypatch):
    async def _fake_run_turn(**kw):
        return {"reply": "ok", "intent": "product", "is_hot_lead": False}

    monkeypatch.setattr("backend.api.chat.run_turn", _fake_run_turn)

    resp = client.post("/chat/message", json={
        "session_id": "00000000-0000-0000-0000-000000000000",
        "text": "привет",
    })
    assert resp.status_code == 404


def test_message_increments_message_count(client, db_factory, monkeypatch):
    reg = client.post("/chat/register", json={"name": "Петр", "email": "petr@example.com"}).json()

    async def _fake_run_turn(**kw):
        return {"reply": "Ок.", "intent": "general", "is_hot_lead": False}

    monkeypatch.setattr("backend.api.chat.run_turn", _fake_run_turn)

    client.post("/chat/message", json={"session_id": reg["session_id"], "text": "вопрос 1"})
    client.post("/chat/message", json={"session_id": reg["session_id"], "text": "вопрос 2"})

    import uuid
    with db_factory() as s:
        sess = s.get(ChatSession, uuid.UUID(reg["session_id"]))
        assert sess.message_count == 2


# ---------------------------------------------------------------------------
# Task 10 — /chat/history
# ---------------------------------------------------------------------------

def test_history_returns_messages(client, monkeypatch):
    reg = client.post("/chat/register", json={"name": "Мария", "email": "maria@example.com"}).json()
    sid = reg["session_id"]

    async def _fake_run_turn(**kw):
        return {"reply": "Вот ответ.", "intent": "general", "is_hot_lead": False}

    monkeypatch.setattr("backend.api.chat.run_turn", _fake_run_turn)

    client.post("/chat/message", json={"session_id": sid, "text": "вопрос"})

    resp = client.get(f"/chat/history/{sid}")
    assert resp.status_code == 200
    msgs = resp.json()
    assert len(msgs) == 2  # user + assistant
    assert msgs[0]["role"] == "user"
    assert msgs[1]["role"] == "assistant"


def test_history_битый_id_404_а_не_500(client):
    """Аудит 02.10.2026: мусор вместо UUID ронял ручку в 500."""
    resp = client.get("/chat/history/notauuid")
    assert resp.status_code == 404


def test_register_marks_lead_source_for_panel_badge(client, db_factory):
    """Панель читает источник из utm_source — лид из чата должен быть «chat_widget»."""
    client.post("/chat/register", json={"name": "Игорь", "email": "igor@example.com"})
    db = db_factory()
    lead = db.execute(select(InboundLead).where(InboundLead.email == "igor@example.com")).scalar_one()
    assert lead.utm.get("utm_source") == "chat_widget"


def test_sessions_lists_conversations_with_contact_and_last_message(client, monkeypatch):
    async def _fake_run_turn(**kw):
        return {"reply": "Сайт с ботом — от 30 000 ₽.", "intent": "price", "is_hot_lead": True}

    monkeypatch.setattr("backend.api.chat.run_turn", _fake_run_turn)
    reg = client.post("/chat/register", json={"name": "Вера", "phone": "+79005556677"}).json()
    client.post("/chat/message", json={"session_id": reg["session_id"], "text": "Сколько стоит сайт?"})

    resp = client.get("/chat/sessions")
    assert resp.status_code == 200
    row = next(r for r in resp.json() if r["session_id"] == reg["session_id"])
    assert row["name"] == "Вера"
    assert row["phone"] == "+79005556677"
    assert row["messages"] == 2
    assert row["first_question"] == "Сколько стоит сайт?"
