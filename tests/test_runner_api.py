"""Ручки исполнителя очереди /runner (ассистент, этап 1).

Спека: docs/superpowers/specs/2026-11-13-assistant-design.md, §3а.
Исполнитель читает чужие сайты без присмотра, поэтому его ключ открывает только
очередь и запись «своей» карточки — не отправку, не Hunter.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.core.settings import settings
from backend.db.models import AssistantJob, Base, Prospect, ProspectStatus
from backend.main import app
from tests.conftest import register_sqlite_json_merge

TOKEN = "test-runner-token"
GOOD_BODY = "Здравствуйте! Спрашиваю, потому что вечером заявку оставить негде."
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture()
def db_factory():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory, monkeypatch):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(settings, "kp_runner_token", TOKEN)
    monkeypatch.setattr(settings, "kp_runner_daily_limit", 2)
    monkeypatch.setattr(settings, "kp_runner_job_timeout_min", 60)
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def alerts(monkeypatch):
    """Telegram глушим и запоминаем, что ушло бы Михаилу."""
    import backend.api.runner as runner
    import backend.services.prospect_telegram as pt
    sent: list[str] = []

    async def _alert(text, buttons=None, topic=None):
        sent.append(text)
        return True

    async def _noop(pid):
        return None
    monkeypatch.setattr(runner, "notify_mikhail", _alert)
    monkeypatch.setattr(pt, "notify_new_prospect", _noop)
    return sent


def _prospect(db_factory, status, name="Рондо", email="a@b.ru", website="https://rondo.ru",
              choice=None, created_shift_min=0) -> uuid.UUID:
    with db_factory() as s:
        p = Prospect(source="2gis", source_id=uuid.uuid4().hex, name=name, status=status,
                     email=email, website=website, choice=choice,
                     razbor={"card": {"rating": 4.8},
                             "hooks": [{"n": 1, "title": "Ответ 24/7"}],
                             "approaches": [{"code": "А"}]},
                     created_at=datetime.now(timezone.utc) + timedelta(minutes=created_shift_min))
        s.add(p)
        s.commit()
        return p.id


def _job(db_factory, pid, kind="research", status="running", minutes_ago=0, error=None) -> uuid.UUID:
    with db_factory() as s:
        at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
        j = AssistantJob(kind=kind, prospect_id=pid, status=status, started_at=at, error=error,
                         finished_at=None if status == "running" else at)
        s.add(j)
        s.commit()
        return j.id


# --- доступ ---------------------------------------------------------------

def test_без_ключа_и_с_чужим_ключом_401(client):
    assert client.post("/runner/jobs/claim").status_code == 401
    assert client.post("/runner/jobs/claim", headers={"Authorization": "Bearer alien-token"}).status_code == 401


def test_ключ_не_задан_на_сервере_503(client, monkeypatch):
    monkeypatch.setattr(settings, "kp_runner_token", None)
    assert client.post("/runner/jobs/claim", headers=AUTH).status_code == 503


def test_у_исполнителя_только_очередь_и_своя_карточка():
    """Ни отправки письма, ни Hunter, ни мессенджера под ключом исполнителя нет."""
    paths = {(m.upper(), path) for path, ops in app.openapi()["paths"].items()
             if path.startswith("/runner") for m in ops}
    assert paths == {
        ("POST", "/runner/jobs/claim"),
        ("POST", "/runner/jobs/{job_id}/finish"),
        ("POST", "/runner/jobs/{job_id}/niches"),   # 16.11: итог анализа ниш, только в свою задачу
        ("PUT", "/runner/prospects/{prospect_id}/followup"),   # этап 3: дожим, только в свою карточку
        ("POST", "/runner/prospects"),
        ("PUT", "/runner/prospects/{prospect_id}/letters"),
    }


# --- выбор задачи ------------------------------------------------------------

def test_пусто_нет_задачи(client):
    r = client.post("/runner/jobs/claim", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"job": None}


def test_письмо_по_выбору_раньше_разбора_очереди(client, db_factory):
    _prospect(db_factory, ProspectStatus.QUEUED, name="Очередь")
    pid = _prospect(db_factory, ProspectStatus.CHOSEN, name="Экошкаф",
                    choice={"hooks": [1], "approach": "А"})
    job = client.post("/runner/jobs/claim", headers=AUTH).json()["job"]
    assert job["kind"] == "letters"
    assert job["prospect"]["id"] == str(pid)
    assert job["prospect"]["choice"] == {"hooks": [1], "approach": "А"}


def test_по_одной_задаче_за_раз(client, db_factory):
    _prospect(db_factory, ProspectStatus.QUEUED, name="Первый")
    _prospect(db_factory, ProspectStatus.QUEUED, name="Второй")
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"] is not None
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"] is None


def test_очередь_без_сайта_не_разбирается_с_почтой_первой(client, db_factory):
    _prospect(db_factory, ProspectStatus.QUEUED, name="Без сайта", website=None)
    _prospect(db_factory, ProspectStatus.QUEUED, name="Без почты", email=None, created_shift_min=-5)
    pid = _prospect(db_factory, ProspectStatus.QUEUED, name="С почтой")
    job = client.post("/runner/jobs/claim", headers=AUTH).json()["job"]
    assert job["kind"] == "research" and job["prospect"]["id"] == str(pid)
    assert job["prospect"]["razbor"]["card"] == {"rating": 4.8}


def test_дневной_лимит_разборов(client, db_factory):
    for n in range(2):
        _job(db_factory, _prospect(db_factory, ProspectStatus.RESEARCHED, name=f"было {n}"),
             status="done", minutes_ago=10)
    _prospect(db_factory, ProspectStatus.QUEUED)
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"] is None


def test_лимит_не_держит_письма(client, db_factory):
    for n in range(2):
        _job(db_factory, _prospect(db_factory, ProspectStatus.RESEARCHED, name=f"было {n}"),
             status="done", minutes_ago=10)
    _prospect(db_factory, ProspectStatus.CHOSEN, choice={"hooks": [1], "approach": "А"})
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"]["kind"] == "letters"


def test_зависшая_задача_считается_упавшей(client, db_factory):
    pid = _prospect(db_factory, ProspectStatus.QUEUED)
    old = _job(db_factory, pid, minutes_ago=61)
    job = client.post("/runner/jobs/claim", headers=AUTH).json()["job"]
    assert job is not None and job["id"] != str(old)
    with db_factory() as s:
        j = s.get(AssistantJob, old)
        assert j.status == "failed" and j.error == "timeout"


def test_после_двух_падений_карточку_не_берём(client, db_factory):
    pid = _prospect(db_factory, ProspectStatus.QUEUED)
    _job(db_factory, pid, status="failed", minutes_ago=30, error="x")
    _job(db_factory, pid, status="failed", minutes_ago=20, error="x")
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"] is None


# --- запись только своей карточки ------------------------------------------

def _claim(client):
    return client.post("/runner/jobs/claim", headers=AUTH).json()["job"]


def test_разбор_кладётся_только_в_карточку_текущей_задачи(client, db_factory):
    mine = _prospect(db_factory, ProspectStatus.QUEUED, name="Своя")
    other = _prospect(db_factory, ProspectStatus.RESEARCHED, name="Чужая")
    job = _claim(client)
    with db_factory() as s:
        other_p = s.get(Prospect, other)
        other_key = {"source": other_p.source, "source_id": other_p.source_id}
        mine_p = s.get(Prospect, mine)
        mine_key = {"source": mine_p.source, "source_id": mine_p.source_id}
    assert client.post("/runner/prospects", headers=AUTH,
                       json={**other_key, "name": "Подмена"}).status_code == 403
    r = client.post("/runner/prospects", headers=AUTH,
                    json={**mine_key, "name": "Своя", "summary": "корень", "razbor": GOOD_RAZBOR})
    assert r.status_code == 200 and r.json()["status"] == "researched"
    assert job["prospect"]["id"] == str(mine)


GOOD_RAZBOR = {"hooks": [{"n": 1, "title": "Сроки"}], "approaches": [{"code": "А", "first_line": "Про сроки"}]}


def test_разбор_не_по_шаблону_исполнителю_не_принимается(client, db_factory):
    """16.11 «СВ-детейлинг»: зацепки без номеров и без заходов — 422 с причинами, исполнитель исправит."""
    mine = _prospect(db_factory, ProspectStatus.QUEUED, name="Своя")
    _claim(client)
    with db_factory() as s:
        p = s.get(Prospect, mine)
        key = {"source": p.source, "source_id": p.source_id}
    r = client.post("/runner/prospects", headers=AUTH,
                    json={**key, "name": "Своя", "summary": "корень", "razbor": {"hooks": [{"title": "Сроки"}]}})
    assert r.status_code == 422 and r.json()["detail"]["check"]["разбор"]
    with db_factory() as s:
        assert s.get(Prospect, mine).status == ProspectStatus.QUEUED


def test_письма_только_в_карточку_текущей_задачи(client, db_factory):
    mine = _prospect(db_factory, ProspectStatus.CHOSEN, choice={"hooks": [1], "approach": "А"})
    other = _prospect(db_factory, ProspectStatus.CHOSEN, name="Чужая",
                      choice={"hooks": [1], "approach": "А"}, created_shift_min=5)
    _claim(client)
    letters = {"variants": [{"approach": "А", "subject": "Тема", "body": GOOD_BODY}],
               "recommended": "А", "kp_html": "<p>КП</p>"}
    assert client.put(f"/runner/prospects/{other}/letters", headers=AUTH, json=letters).status_code == 403
    r = client.put(f"/runner/prospects/{mine}/letters", headers=AUTH, json=letters)
    assert r.status_code == 200 and r.json()["status"] == "drafted"


def test_без_ключа_записать_нельзя(client, db_factory):
    pid = _prospect(db_factory, ProspectStatus.CHOSEN, choice={"hooks": [1], "approach": "А"})
    assert client.put(f"/runner/prospects/{pid}/letters", json={}).status_code == 401


# --- завершение и уведомления ------------------------------------------------

def test_письмо_готово_сообщение_михаилу(client, db_factory, alerts):
    pid = _prospect(db_factory, ProspectStatus.CHOSEN, name="Экошкаф",
                    choice={"hooks": [1], "approach": "А"})
    job = _claim(client)
    client.put(f"/runner/prospects/{pid}/letters", headers=AUTH, json={
        "variants": [{"approach": "А", "subject": "Тема", "body": GOOD_BODY}],
        "recommended": "А", "kp_html": "<p>КП</p>"})
    r = client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH,
                    json={"ok": True, "cost_usd": 0.42, "usage": {"output_tokens": 900}})
    assert r.status_code == 200 and r.json()["status"] == "done"
    assert any("Письмо готово" in a and "Экошкаф" in a for a in alerts)
    with db_factory() as s:
        j = s.get(AssistantJob, uuid.UUID(job["id"]))
        assert j.cost_usd == 0.42 and j.usage == {"output_tokens": 900} and j.finished_at


def test_успех_без_письма_в_карточке_это_падение(client, db_factory, alerts):
    _prospect(db_factory, ProspectStatus.CHOSEN, name="Экошкаф", choice={"hooks": [1], "approach": "А"})
    job = _claim(client)
    r = client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": True})
    assert r.json()["status"] == "failed"
    assert any("Экошкаф" in a for a in alerts)


def test_падение_с_той_же_причиной_не_повторяем(client, db_factory, alerts):
    pid = _prospect(db_factory, ProspectStatus.QUEUED)
    _job(db_factory, pid, status="failed", minutes_ago=5, error="limit: usage limit reached")
    job = _claim(client)
    client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH,
                json={"ok": False, "error": "limit: usage limit reached"})
    assert alerts == []


def test_новая_причина_падения_сообщается(client, db_factory, alerts):
    _prospect(db_factory, ProspectStatus.QUEUED, name="Рондо")
    job = _claim(client)
    client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": False, "error": "claude упал"})
    assert len(alerts) == 1 and "claude упал" in alerts[0]


def test_повторно_завершить_нельзя(client, db_factory):
    _prospect(db_factory, ProspectStatus.QUEUED)
    job = _claim(client)
    client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": False, "error": "x"})
    r = client.post(f"/runner/jobs/{job['id']}/finish", headers=AUTH, json={"ok": False, "error": "x"})
    assert r.status_code == 409


def test_разборы_на_паузе_исполнитель_берёт_только_письма(client, db_factory):
    """Решение Михаила 14.11: разборы очереди — пауза, письма по кнопкам работают."""
    _prospect(db_factory, ProspectStatus.QUEUED, name="Очередь")
    r = client.post("/runner/jobs/claim?kinds=letters", headers=AUTH)
    assert r.json()["job"] is None
    _prospect(db_factory, ProspectStatus.CHOSEN, name="Выбран", choice={"hooks": [1], "approach": "А"})
    assert client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]["kind"] == "letters"


def test_письмо_с_замечаниями_исполнителю_не_принимается(client, db_factory):
    """Этап 1.5: проверка текста кодом — исполнитель получает причины и переписывает."""
    pid = _prospect(db_factory, ProspectStatus.CHOSEN, choice={"hooks": [1], "approach": "А"})
    _claim(client)
    bad = {"variants": [{"approach": "А", "subject": "Тема", "body": "Вы видели, что у вас нет записи?!!"}],
           "recommended": "А", "kp_html": "<p>КП</p>"}
    r = client.put(f"/runner/prospects/{pid}/letters", headers=AUTH, json=bad)
    assert r.status_code == 422
    assert any("видели" in x for x in r.json()["detail"]["check"]["А"])
    with db_factory() as s:
        assert s.get(Prospect, pid).status == ProspectStatus.CHOSEN


def _requested(db_factory, name) -> uuid.UUID:
    pid = _prospect(db_factory, ProspectStatus.QUEUED, name=name)
    with db_factory() as s:
        p = s.get(Prospect, pid)
        p.razbor = {**p.razbor, "research_requested_at": "2026-11-16T05:00:00+00:00"}
        s.commit()
    return pid


def test_отмеченные_михаилом_разбираются_и_на_паузе(client, db_factory):
    """16.11: кнопка «Разобрать» — отмеченная карточка идёт даже при kinds=letters, раньше остальной очереди."""
    _prospect(db_factory, ProspectStatus.QUEUED, name="Не отмечен", created_shift_min=-60)
    pid = _requested(db_factory, "Отмечен")
    job = client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]
    assert job["kind"] == "research" and job["prospect"]["id"] == str(pid)


def test_письма_раньше_отмеченных(client, db_factory):
    _requested(db_factory, "Отмечен")
    _prospect(db_factory, ProspectStatus.CHOSEN, name="Выбран", choice={"hooks": [1], "approach": "А"})
    assert client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]["kind"] == "letters"


def test_отмеченные_не_держит_дневной_лимит(client, db_factory):
    for n in range(2):
        _job(db_factory, _prospect(db_factory, ProspectStatus.RESEARCHED, name=f"было {n}"),
             status="done", minutes_ago=10)
    pid = _requested(db_factory, "Отмечен")
    assert client.post("/runner/jobs/claim", headers=AUTH).json()["job"]["prospect"]["id"] == str(pid)


def test_письмо_уже_ушло_карточку_не_берём(client, db_factory):
    """16.11 «644 Авто»: статус chosen, а письмо уже отправлено → исполнитель взял и упал 409 already_sent."""
    pid = _prospect(db_factory, ProspectStatus.CHOSEN, name="644 Авто", choice={"hooks": [1], "approach": "А"})
    with db_factory() as s:
        p = s.get(Prospect, pid)
        p.letters = {"sent": {"at": "2026-11-16T08:00:00+00:00", "to": "a@b.ru"}}
        s.commit()
    assert client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"] is None
