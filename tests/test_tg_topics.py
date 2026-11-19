"""Бот Михаила по темам группы-форума (спека 2026-11-19-bot-topics-design.md)."""
from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import Base, TgTopic
from backend.services import notify, tg_topics

ME, GROUP = "777", "-100555"


@pytest.fixture()
def tg(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", f)
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", ME)
    monkeypatch.setattr(settings, "assistant_chat_id", GROUP)
    monkeypatch.setattr(notify, "studio_bot_token", lambda: "tok")
    monkeypatch.setattr(tg_topics, "_failed", set())
    out = {"sent": [], "created": [], "fail_create": False}

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content)
        if req.url.path.endswith("/createForumTopic"):
            if out["fail_create"]:
                return httpx.Response(400, json={"ok": False, "description": "not enough rights"})
            out["created"].append(body["name"])
            return httpx.Response(200, json={"ok": True, "result": {"message_thread_id": 100 + len(out["created"])}})
        out["sent"].append(body)
        return httpx.Response(200, json={"ok": True, "result": {}})
    monkeypatch.setattr(notify, "telegram_client", lambda t: httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    out["factory"] = f
    return out


def send(chat, text="x", topic=None):
    return asyncio.run(notify.send_telegram_message(chat, text, topic=topic))


def thread_of(tg, text):
    return next(m.get("message_thread_id") for m in tg["sent"] if m["text"] == text)


def test_без_группы_всё_как_раньше(tg, monkeypatch):
    monkeypatch.setattr(settings, "assistant_chat_id", None)
    send(ME, "отчёт", topic="exchange")
    assert tg["created"] == [] and "message_thread_id" not in tg["sent"][0] and tg["sent"][0]["chat_id"] == ME


def test_темы_создаются_один_раз_все_сразу(tg):
    send(GROUP, "заказ", topic="exchange")
    assert tg["created"] == ["🧾 Биржи", "📨 Холодные", "📸 Instagram", "🤖 Ассистент"]
    assert thread_of(tg, "заказ") == 101
    send(GROUP, "директ", topic="instagram")
    send(GROUP, "отчёт")
    assert len(tg["created"]) == 4
    assert thread_of(tg, "директ") == 103 and thread_of(tg, "отчёт") == 104
    assert sum("тема готова" in m["text"] for m in tg["sent"]) == 4


def test_ответ_в_тему_откуда_спросили(tg):
    send(GROUP, "подготовка", topic="exchange")
    token = tg_topics.incoming.set(103)
    try:
        send(GROUP, "ответ на кнопку", topic="exchange")
    finally:
        tg_topics.incoming.reset(token)
    assert thread_of(tg, "ответ на кнопку") == 103


def test_клиентам_тема_не_ставится(tg):
    send("123456", "ваш клип готов", topic="instagram")
    assert "message_thread_id" not in tg["sent"][-1] and tg["created"] == []


def test_тема_не_создалась_пишем_в_группу(tg):
    tg["fail_create"] = True
    assert send(GROUP, "заказ", topic="exchange")
    assert "message_thread_id" not in tg["sent"][-1]


def test_кнопку_в_группе_жмёт_только_михаил(tg):
    assert tg_topics.is_mikhail(ME, GROUP)
    assert tg_topics.is_mikhail(ME, ME)
    assert not tg_topics.is_mikhail("999", GROUP)     # другой участник группы
    assert not tg_topics.is_mikhail(ME, "-100999")     # чужая группа


def test_старый_служебный_чат_группой_работает(tg, monkeypatch):
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "-100777")
    monkeypatch.setattr(settings, "assistant_chat_id", None)
    assert tg_topics.is_mikhail("12345", "-100777")


def test_id_в_группе_от_михаила(tg, monkeypatch):
    monkeypatch.setattr(settings, "assistant_chat_id", None)
    from backend.api.telegram import handle_update
    upd = {"message": {"text": "/id", "chat": {"id": -100888, "type": "supergroup"}, "from": {"id": int(ME)}}}
    asyncio.run(handle_update(upd))
    assert "ASSISTANT_CHAT_ID=-100888" in tg["sent"][-1]["text"]
    n = len(tg["sent"])
    upd["message"]["from"] = {"id": 5}
    asyncio.run(handle_update(upd))
    assert len(tg["sent"]) == n


def test_апдейт_из_темы_задаёт_тему_ответа(tg, monkeypatch):
    seen = []

    async def fake(update):
        seen.append(tg_topics.incoming.get())
    import backend.api.telegram as api_tg
    monkeypatch.setattr(api_tg, "_handle_update", fake)
    asyncio.run(api_tg.handle_update({"callback_query": {"message": {"message_thread_id": 103,
                                                                     "is_topic_message": True}}}))
    assert seen == [103] and tg_topics.incoming.get() is None


def test_id_тем_в_базе(tg):
    send(GROUP, "заказ", topic="exchange")
    with tg["factory"]() as s:
        assert s.get(TgTopic, {"chat_id": GROUP, "key": "cold"}).thread_id == 102
