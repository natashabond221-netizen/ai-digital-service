"""Исполнитель: анализ ниш по команде Михаила (16.11) — задача без карточки.

Веб-поиск у исполнителя только для этого вида; итог проверяется строгой схемой и приходит
Михаилу списком с кнопками «🔎 ниша» — кнопка лишь строит план поиска с ценой.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from backend.db.models import AssistantJob, ProspectStatus
from tests.test_runner_api import AUTH, _prospect, alerts, client, db_factory  # noqa: F401 — фикстуры

NICHES = {"summary": "Спрос растёт на кухни и оклейку.",
          "niches": [{"niche": "кухни на заказ", "query_2gis": "кухни на заказ", "why": "много заявок вечером",
                      "demand": "сезон ремонтов", "sources": ["https://example.ru/a"], "fit": "теряют обращения",
                      "risk": "много сетей"},
                     {"niche": "оклейка авто", "query_2gis": "оклейка автомобилей", "why": "дорогой чек",
                      "demand": "весна", "sources": [], "fit": "запись вручную", "risk": ""}]}


def _niches_job(db_factory, status="queued", minutes_ago=0) -> uuid.UUID:
    with db_factory() as s:
        j = AssistantJob(kind="niches", status=status, args={"cities": ["Москва", "Казань"], "focus": None},
                         started_at=datetime.now(timezone.utc) - timedelta(minutes=minutes_ago))
        s.add(j)
        s.commit()
        return j.id


def _requested(db_factory):
    pid = _prospect(db_factory, ProspectStatus.QUEUED, name="Отмечен")
    with db_factory() as s:
        from backend.db.models import Prospect
        p = s.get(Prospect, pid)
        p.razbor = {**p.razbor, "research_requested_at": "x"}
        s.commit()


def test_анализ_ниш_после_писем_раньше_отмеченных(client, db_factory):
    _requested(db_factory)
    jid = _niches_job(db_factory)
    _prospect(db_factory, ProspectStatus.CHOSEN, name="Выбран", choice={"hooks": [1], "approach": "А"})
    assert client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]["kind"] == "letters"
    with db_factory() as s:
        from backend.db.models import Prospect
        s.query(AssistantJob).filter(AssistantJob.kind == "letters").update({"status": "done"})
        s.query(Prospect).filter(Prospect.name == "Выбран").update({"status": ProspectStatus.DRAFTED})
        s.commit()
    job = client.post("/runner/jobs/claim?kinds=letters", headers=AUTH).json()["job"]
    assert job == {"id": str(jid), "kind": "niches", "args": {"cities": ["Москва", "Казань"], "focus": None},
                   "prospect": None}
    with db_factory() as s:
        assert s.get(AssistantJob, jid).status == "running"


def test_итог_ниш_по_схеме_и_михаилу_с_кнопками(client, db_factory, monkeypatch):
    import backend.api.runner as runner
    sent = []

    async def _notify(text, buttons=None, topic=None):
        sent.append((text, buttons))
    monkeypatch.setattr(runner, "notify_mikhail", _notify)
    jid = _niches_job(db_factory, status="running")
    assert client.post(f"/runner/jobs/{jid}/niches", headers=AUTH, json=NICHES).status_code == 200
    r = client.post(f"/runner/jobs/{jid}/finish", headers=AUTH, json={"ok": True})
    assert r.json() == {"status": "done"}
    text, buttons = sent[0]
    assert "Москва, Казань" in text and "1. кухни на заказ" in text and "https://example.ru/a" in text
    assert [b[0]["callback_data"] for b in buttons] == [f"asst:nf:{jid}:0", f"asst:nf:{jid}:1"]


def test_ниши_без_итога_это_падение(client, db_factory, alerts):  # noqa: F811
    jid = _niches_job(db_factory, status="running")
    assert client.post(f"/runner/jobs/{jid}/finish", headers=AUTH, json={"ok": True}).json() == {"status": "failed"}
    assert "анализ ниш не положен" in alerts[0]


def test_итог_ниш_строгая_схема(client, db_factory):
    jid = _niches_job(db_factory, status="running")
    bad = {"summary": "x", "niches": [{**NICHES["niches"][0], "why": "я" * 2000}]}
    assert client.post(f"/runner/jobs/{jid}/niches", headers=AUTH, json=bad).status_code == 422
    many = {"summary": "x", "niches": [NICHES["niches"][0]] * 8}
    assert client.post(f"/runner/jobs/{jid}/niches", headers=AUTH, json=many).status_code == 422


def test_итог_ниш_только_в_свою_задачу(client, db_factory):
    jid = _niches_job(db_factory, status="queued")
    assert client.post(f"/runner/jobs/{jid}/niches", headers=AUTH, json=NICHES).status_code == 403
    assert client.post(f"/runner/jobs/{uuid.uuid4()}/niches", headers=AUTH, json=NICHES).status_code == 403
    assert client.post(f"/runner/jobs/{jid}/niches", json=NICHES).status_code == 401


def test_зависший_анализ_падает_а_ждущий_нет(client, db_factory):
    old = _niches_job(db_factory, status="running", minutes_ago=120)
    client.post("/runner/jobs/claim", headers=AUTH)
    with db_factory() as s:
        assert s.get(AssistantJob, old).status == "failed"
