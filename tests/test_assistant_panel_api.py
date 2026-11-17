"""Вкладка «🤖 Ассистент» в панели, этап 4: ручки чтения ленты, шагов, расходов и кнопки плана.

Ручки под /leads/assistant — их закрывает тот же пароль nginx, что /leads (deploy/nginx).
План: docs/superpowers/plans/2026-11-17-assistant-stage4.md, блок А.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api import assistant_panel
from backend.api.leads import get_db
from backend.db.models import AssistantJob, AssistantStep, AssistantTask, Base, HunterJob
from backend.main import app

NOW = datetime(2026, 11, 17, 9, 0, tzinfo=timezone.utc)   # 12:00 МСК


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    monkeypatch.setattr(assistant_panel, "_now", lambda: NOW)
    yield {"c": TestClient(app), "f": f}
    app.dependency_overrides.clear()


def _task(s, text, status="done", cost=None, at=NOW):
    t = AssistantTask(source="voice", raw_text=text, intent="report", status=status, cost_usd=cost, created_at=at)
    s.add(t)
    s.flush()
    return t


def test_лента_новые_сверху_и_шаги_по_порядку(env):
    with env["f"]() as s:
        old = _task(s, "что за вчера", at=NOW - timedelta(hours=2))
        new = _task(s, "найди 10 мебельных", status="waiting_approval", cost=0.002)
        s.add_all([AssistantStep(task_id=new.id, n=2, node="plan", output={"steps": 1}),
                   AssistantStep(task_id=new.id, n=1, node="understand", input={"text": "найди"},
                                 reasoning="поиск", tool_call=None, output={"intent": "find_companies"})])
        s.commit()
        new_id, old_id = str(new.id), str(old.id)
    items = env["c"].get("/leads/assistant/tasks").json()["items"]
    assert [i["id"] for i in items] == [new_id, old_id]
    assert items[0]["status"] == "waiting_approval" and items[0]["cost_usd"] == 0.002
    one = env["c"].get(f"/leads/assistant/tasks/{new_id}").json()
    assert [st["node"] for st in one["steps"]] == ["understand", "plan"]
    assert one["steps"][0]["reasoning"] == "поиск" and one["steps"][0]["input"] == {"text": "найди"}


def test_нет_задачи_404(env):
    assert env["c"].get("/leads/assistant/tasks/00000000-0000-0000-0000-000000000000").status_code == 404


def test_кнопки_зовут_те_же_approve_cancel_что_бот(env, monkeypatch):
    calls = []

    async def fake_approve(task_id):
        calls.append(("approve", task_id))
        return {"reply": "запустил"}
    monkeypatch.setattr(assistant_panel.graph, "approve", fake_approve)
    monkeypatch.setattr(assistant_panel.graph, "cancel", lambda task_id: calls.append(("cancel", task_id)) or "Отменил")
    tid = "11111111-1111-1111-1111-111111111111"
    assert env["c"].post(f"/leads/assistant/tasks/{tid}/approve").json() == {"reply": "запустил"}
    assert env["c"].post(f"/leads/assistant/tasks/{tid}/cancel").json() == {"reply": "Отменил"}
    assert calls == [("approve", tid), ("cancel", tid)]


def test_расходы_за_сутки_мск_и_месяц(env):
    with env["f"]() as s:
        _task(s, "сегодня", cost=0.01)
        _task(s, "вчера", cost=0.02, at=NOW - timedelta(days=1))
        _task(s, "прошлый месяц", cost=5.0, at=NOW - timedelta(days=30))
        t = _task(s, "голос", cost=None)
        s.add(AssistantStep(task_id=t.id, n=1, node="voice", output={"chars": 120}, cost_usd=0.004))
        s.add(AssistantJob(kind="research", status="done", cost_usd=0.5, started_at=NOW))
        s.add(HunterJob(status="done", params={}, stats={"apify_charged_usd": 0.3}, started_at=NOW - timedelta(days=2)))
        s.commit()
    c = env["c"].get("/leads/assistant/costs").json()
    assert c["day"] == {"voice": 0.004, "runner": 0.5, "apify": 0.0, "voice_chars": 120}
    assert c["month"] == {"voice": 0.004, "runner": 0.5, "apify": 0.3, "voice_chars": 120}
