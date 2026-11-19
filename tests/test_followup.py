"""Дожим (этап 3, решение Михаила 16.11): открыл и молчит 3 дня / не открыл 5 дней → второе
письмо пишет исполнитель → Михаил отправляет кнопкой в панели. Одно второе письмо на компанию.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.api.prospects as api
from backend.api.leads import get_db
from backend.channels.base import SendResult, SendStatus
from backend.core.settings import settings
from backend.db.models import AssistantJob, Base, Prospect, ProspectEvent, ProspectStatus
from backend.main import app
from backend.services import followup
from tests.conftest import register_sqlite_json_merge

NOW = datetime(2026, 11, 20, 6, 0, tzinfo=timezone.utc)
TOKEN = "test-runner-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def f(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", factory)
    return factory


def _sent(f, name, days_ago, events=(), channel=None, status=ProspectStatus.SENT, followup_=None, email="a@b.ru"):
    at = NOW - timedelta(days=days_ago)
    sent = {"at": at.isoformat(), "to": email, "subject": "Заявки после 18:00", "body": "Здравствуйте! Первое."}
    if channel:
        sent["channel"] = channel
    letters = {"sent": sent, **({"followup": followup_} if followup_ else {})}
    with f() as s:
        p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, status=status, email=email,
                     razbor={"hooks": [{"n": 1}]}, razbor_md="# разбор", letters=letters)
        s.add(p)
        s.flush()
        s.add(ProspectEvent(prospect_id=p.id, kind="sent", at=at))
        for kind, d in events:
            s.add(ProspectEvent(prospect_id=p.id, kind=kind, at=NOW - timedelta(days=d)))
        s.commit()
        return p.id


# --- кого дожимать -----------------------------------------------------------

def test_кандидаты_дожима(f):
    _sent(f, "Открыл давно", 5, events=[("opened", 4)])
    _sent(f, "Перешёл", 6, events=[("clicked", 3)])
    _sent(f, "Молчит неделю", 6)
    _sent(f, "Открыл вчера", 2, events=[("opened", 1)])
    _sent(f, "Не открыл 4 дня", 4)
    _sent(f, "Ответил", 6, events=[("opened", 5), ("replied", 4)], status=ProspectStatus.REPLIED)
    _sent(f, "Ответил, статус не сменился", 6, events=[("replied", 4)])
    _sent(f, "Не доставлено", 6, events=[("bounced", 6)])
    _sent(f, "Мессенджер", 6, channel="whatsapp")
    _sent(f, "Уже дожат", 6, followup_={"reason": "silent"})
    with f() as s:
        found = {p.name: reason for p, reason in followup.candidates(s, NOW)}
    assert found == {"Открыл давно": "opened", "Перешёл": "opened", "Молчит неделю": "silent"}


def test_дожим_ставит_задачу_исполнителю_один_раз(f):
    pid = _sent(f, "Открыл давно", 5, events=[("opened", 4)])
    with f() as s:
        assert followup.queue_followups(s, NOW) == ["Открыл давно"]
        assert followup.queue_followups(s, NOW) == []
        job = s.scalars(select(AssistantJob)).one()
        p = s.get(Prospect, pid)
    assert job.kind == "followup" and job.status == "queued" and job.prospect_id == pid
    assert job.args == {"reason": "opened"} and p.letters["followup"]["reason"] == "opened"


# --- исполнитель ---------------------------------------------------------------

@pytest.fixture()
def client(f, monkeypatch):
    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(settings, "kp_runner_token", TOKEN)
    monkeypatch.setattr(settings, "kp_runner_job_timeout_min", 60)
    import backend.api.runner as runner
    sent: list[str] = []

    async def _notify(text, buttons=None, topic=None):
        sent.append(text)
    monkeypatch.setattr(runner, "notify_mikhail", _notify)
    c = TestClient(app)
    c.alerts = sent
    yield c
    app.dependency_overrides.clear()


GOOD = {"subject": "Вечерние заявки", "body": "Здравствуйте! Пишу ещё раз коротко, потому что вечером "
                                              "заявку оставить негде. Удобно созвониться на 10 минут?"}


def _queued(f, client):
    pid = _sent(f, "Рондо", 5, events=[("opened", 4)])
    with f() as s:
        followup.queue_followups(s, NOW)
    return pid, client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]


def test_исполнитель_берёт_дожим_с_первым_письмом(f, client):
    pid, job = _queued(f, client)
    assert job["kind"] == "followup" and job["prospect"]["id"] == str(pid)
    assert job["followup"] == {"reason": "opened", "first": {"subject": "Заявки после 18:00",
                                                             "body": "Здравствуйте! Первое."}}


def test_дожим_проверка_текста_и_уведомление(f, client):
    pid, job = _queued(f, client)
    bad = client.put(f"/runner/prospects/{pid}/followup", headers=AUTH,
                     json={"subject": "Предлагаю скидку", "body": "Вы видели, что у вас нет записи? 5000 ₽"})
    assert bad.status_code == 422 and bad.json()["detail"]["check"]["дожим"]
    assert client.put(f"/runner/prospects/{pid}/followup", headers=AUTH, json=GOOD).status_code == 200
    assert client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": True}).json() == {"status": "done"}
    assert "Дожим готов: Рондо" in client.alerts[0] and "Вечерние заявки" in client.alerts[0]
    with f() as s:
        assert s.get(Prospect, pid).letters["followup"]["draft"]["subject"] == "Вечерние заявки"


def test_дожим_только_в_свою_задачу(f, client):
    other = _sent(f, "Чужой", 1)   # не кандидат — задачи на него нет
    _queued(f, client)
    assert client.put(f"/runner/prospects/{other}/followup", headers=AUTH, json=GOOD).status_code == 403


def test_дожим_без_черновика_падение(f, client):
    _, job = _queued(f, client)
    assert client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": True}).json() == {"status": "failed"}


# --- отправка кнопкой ------------------------------------------------------------

@pytest.fixture()
def smtp(monkeypatch):
    sent = []

    class _Channel:
        async def send(self, recipient, subject, body, reply_to=None, html_body=None, copy_to=None,
                       from_name=None):
            assert from_name == "Михаил Горбунов"          # дожим — тоже от имени Михаила (18.11)
            sent.append((recipient.email, subject, body))
            return SendResult(status=SendStatus.SENT)
    monkeypatch.setattr(api, "get_smtp_channel", lambda: _Channel())
    return sent


def _with_draft(f):
    return _sent(f, "Рондо", 5, events=[("opened", 4)],
                 followup_={"reason": "opened", "draft": GOOD})


def test_дожим_уходит_ответом_в_ветку_один_раз(f, client, smtp):
    pid = _with_draft(f)
    r = client.post(f"/leads/prospects/{pid}/send-followup", json={"subject": "Вечерние заявки", "body": GOOD["body"]})
    assert r.status_code == 200
    assert smtp == [("a@b.ru", "Re: Заявки после 18:00", GOOD["body"])]
    with f() as s:
        p = s.get(Prospect, pid)
        kinds = [e.kind for e in s.scalars(select(ProspectEvent).where(ProspectEvent.prospect_id == pid))]
    assert p.letters["followup"]["sent"]["to"] == "a@b.ru" and "followup" in kinds
    again = client.post(f"/leads/prospects/{pid}/send-followup", json={"subject": "Тема", "body": GOOD["body"]})
    assert again.status_code == 409 and len(smtp) == 1


def test_дожим_без_черновика_не_отправить(f, client, smtp):
    pid = _sent(f, "Рондо", 5)
    assert client.post(f"/leads/prospects/{pid}/send-followup", json={"subject": "Тема", "body": GOOD["body"]}).status_code == 409
    assert smtp == []


def test_дожим_в_общем_дневном_лимите(f, client, smtp, monkeypatch):
    monkeypatch.setattr(settings, "prospect_daily_send_limit", 1)
    pid = _with_draft(f)
    _sent(f, "Сегодня", 0)
    r = client.post(f"/leads/prospects/{pid}/send-followup", json={"subject": "Тема", "body": GOOD["body"]})
    assert r.status_code == 429 and smtp == []
