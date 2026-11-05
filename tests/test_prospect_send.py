"""Кнопка «Отправить письмо» в карточке разбора: SMTP, лимит 10 в день, ответы — в ящик агента."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.prospects as api
from backend.api.leads import get_db
from backend.channels.base import SendResult, SendStatus
from backend.core.settings import settings
from backend.db.models import Base, Prospect, ProspectStatus
from backend.main import app
from tests.conftest import register_sqlite_json_merge

LETTERS = {"variants": [{"approach": "А", "subject": "Заявки после 18:00", "body": "Здравствуйте! …\nМихаил, +7 900"}],
           "recommended": "А"}


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    sent = []

    class _Channel:
        async def send(self, recipient, subject, body, reply_to=None):
            sent.append((recipient.email, subject, body, reply_to))
            return SendResult(status=SendStatus.SENT)
    monkeypatch.setattr(api, "get_smtp_channel", lambda: _Channel())
    monkeypatch.setattr(settings, "imap_user", "a.inbox@aidigitalservice.ru")
    monkeypatch.setattr(settings, "imap_password", "x")  # агент ответов читает ящик
    with f() as s:
        p = Prospect(source="2gis", source_id="1", name="ЗМ", email="mr.mebel@mail.ru",
                     status=ProspectStatus.DRAFTED, razbor={}, letters=LETTERS)
        s.add(p); s.commit(); pid = str(p.id)
    yield {"client": TestClient(app), "f": f, "pid": pid, "sent": sent}
    app.dependency_overrides.clear()


def _send(env, **body):
    payload = {"approach": "А", "subject": "Заявки после 18:00", "body": "Здравствуйте! …\nМихаил, +7 900", **body}
    return env["client"].post(f"/leads/prospects/{env['pid']}/send", json=payload)


def test_письмо_уходит_с_ответом_в_ящик_агента(env):
    r = _send(env, subject="Тема поправлена")
    assert r.status_code == 200 and r.json()["status"] == "sent"
    assert env["sent"] == [("mr.mebel@mail.ru", "Тема поправлена", "Здравствуйте! …\nМихаил, +7 900",
                            "a.inbox@aidigitalservice.ru")]
    with env["f"]() as s:
        p = s.get(Prospect, uuid.UUID(env["pid"]))
        assert p.status == ProspectStatus.SENT and p.letters["sent"]["subject"] == "Тема поправлена"
        assert p.letters["sent"]["to"] == "mr.mebel@mail.ru" and p.letters["variants"]  # варианты не затёрты


def test_пропуск_в_тексте_блокирует(env):
    r = _send(env, body="Здравствуйте!\nМихаил, [телефон]")
    assert r.status_code == 422 and "телефон" in r.json()["detail"]
    assert env["sent"] == []


def test_повторно_не_отправляет(env):
    _send(env)
    assert _send(env).status_code == 409 and len(env["sent"]) == 1


def test_без_почты(env):
    with env["f"]() as s:
        s.get(Prospect, uuid.UUID(env["pid"])).email = None; s.commit()
    assert _send(env).status_code == 409 and env["sent"] == []


def test_не_больше_10_в_день(env, monkeypatch):
    monkeypatch.setattr(settings, "prospect_daily_send_limit", 2)
    now = datetime.now(timezone.utc).isoformat()
    with env["f"]() as s:
        for i in range(2):
            s.add(Prospect(source="2gis", source_id=f"x{i}", name="X", status=ProspectStatus.SENT, razbor={},
                           letters={"sent": {"at": now}}))
        s.add(Prospect(source="2gis", source_id="old", name="Y", status=ProspectStatus.SENT, razbor={},
                       letters={"sent": {"at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()}}))
        s.commit()
    r = _send(env)
    assert r.status_code == 429 and env["sent"] == []


def test_почта_не_ушла(env, monkeypatch):
    class _Bad:
        async def send(self, recipient, subject, body, reply_to=None):
            return SendResult(status=SendStatus.RETRY, error="smtp_not_configured")
    monkeypatch.setattr(api, "get_smtp_channel", lambda: _Bad())
    r = _send(env)
    assert r.status_code == 502 and "smtp_not_configured" in r.json()["detail"]
    with env["f"]() as s:
        assert s.get(Prospect, uuid.UUID(env["pid"])).status == ProspectStatus.DRAFTED
