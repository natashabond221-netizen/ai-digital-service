"""Разборы в Telegram: резюме с кнопками, нажатия Михаила, ответы заказчиков."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.services.prospect_telegram as pt
from backend.core.settings import settings
from backend.db.models import Base, Prospect, ProspectStatus
from tests.conftest import register_sqlite_json_merge

ADMIN = "111"
RAZBOR = {"root": "связь на двух менеджерах",
          "hooks": [{"n": 1, "title": "Ответ сразу"}, {"n": 2, "title": "Статус заказа"}],
          "approaches": [{"code": "Б", "first_line": "вопрос Б"}, {"code": "А", "first_line": "вопрос А"}],
          "recommended": "А"}


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    monkeypatch.setattr(pt, "SessionLocal", factory)
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", ADMIN)
    monkeypatch.setattr(pt, "studio_bot_token", lambda: "tok")
    sent, alerts, answers = [], [], []

    async def _send(chat, text, buttons=None, token=None, topic=None):
        sent.append((chat, text, buttons)); return True

    async def _alert(text):
        alerts.append(text); return True

    async def _answer(cid, text):
        answers.append(text)

    monkeypatch.setattr(pt, "send_telegram_message", _send)
    monkeypatch.setattr(pt, "send_telegram_alert", _alert)
    monkeypatch.setattr(pt, "_answer_callback", _answer)
    with factory() as s:
        p = Prospect(source="2gis", source_id="1", name="Золотой мебельщик", city="Пермь",
                     email="Mr.Mebel@mail.ru", summary="резюме", razbor=RAZBOR)
        s.add(p); s.commit(); pid = p.id
    return {"factory": factory, "pid": pid, "sent": sent, "alerts": alerts, "answers": answers}


def _status(env):
    with env["factory"]() as s:
        p = s.get(Prospect, env["pid"])
        return p.status, p.choice


def test_резюме_рекомендованный_заход_первой_строкой(env):
    with env["factory"]() as s:
        text, buttons = pt.build_summary(s.get(Prospect, env["pid"]))
    assert "Золотой мебельщик" in text and "Заход А (рекомендую)" in text
    assert [b["text"] for b in buttons[0]] == ["1+А", "2+А"]
    assert [b["text"] for b in buttons[1]] == ["1+Б", "2+Б"]
    assert buttons[-1][0]["text"] == "Не писать" and "url" in buttons[-1][1]
    assert all(len(b["callback_data"].encode()) <= 64 for row in buttons for b in row if "callback_data" in b)


def test_новый_разбор_уходит_с_кнопками(env):
    asyncio.run(pt.notify_new_prospect(env["pid"]))
    chat, text, buttons = env["sent"][0]
    assert chat == ADMIN and buttons and not env["alerts"]


def test_нажатие_михаила_сохраняет_выбор(env):
    cb = {"id": "c1", "from": {"id": 111}, "data": f"pr:{env['pid']}:2:Б"}
    assert asyncio.run(pt.handle_callback(cb)) is True
    assert _status(env) == (ProspectStatus.CHOSEN, {"hooks": [2], "approach": "Б", "note": None})
    assert "зацепка 2, заход Б" in env["answers"][0]


def test_чужое_нажатие_ничего_не_меняет(env):
    cb = {"id": "c1", "from": {"id": 999}, "data": f"pr:{env['pid']}:1:А"}
    asyncio.run(pt.handle_callback(cb))
    assert _status(env)[0] == ProspectStatus.RESEARCHED
    assert env["answers"] == ["Нет доступа"]


def test_не_писать(env):
    asyncio.run(pt.handle_callback({"id": "c", "from": {"id": 111}, "data": f"pr:{env['pid']}:skip"}))
    assert _status(env)[0] == ProspectStatus.SKIPPED


def test_несуществующая_зацепка_отклоняется(env):
    asyncio.run(pt.handle_callback({"id": "c", "from": {"id": 111}, "data": f"pr:{env['pid']}:7:А"}))
    assert _status(env)[0] == ProspectStatus.RESEARCHED


def test_чужие_кнопки_не_наши(env):
    assert asyncio.run(pt.handle_callback({"id": "c", "from": {"id": 111}, "data": "clip:1"})) is False


def test_ответ_заказчика_приходит_в_telegram(env, monkeypatch):
    """16.11: ботом Студии в чат Михаила (как всё ассистента), а не ботом алертов."""
    import backend.services.assistant_bot as bot
    got = []

    async def _notify(text, buttons=None, topic=None):
        got.append(text)
    monkeypatch.setattr(bot, "notify_mikhail", _notify)
    assert asyncio.run(pt.notify_prospect_reply("mr.mebel@MAIL.ru", "Да, интересно, звоните")) is True
    assert _status(env)[0] == ProspectStatus.REPLIED
    assert "Золотой мебельщик" in got[0] and "Да, интересно" in got[0] and not env["alerts"]
    assert asyncio.run(pt.notify_prospect_reply("other@mail.ru", "x")) is False


def test_апдейт_с_кнопкой_доходит_до_разборов(monkeypatch):
    import backend.api.telegram as tg
    got = []

    async def _cb(cb):
        got.append(cb); return True
    monkeypatch.setattr(pt, "handle_callback", _cb)
    asyncio.run(tg.handle_update({"callback_query": {"id": "c", "data": "pr:x"}}))
    assert got and got[0]["data"] == "pr:x"


def test_нажатие_в_служебной_группе(env, monkeypatch):
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "-100500")
    cb = {"id": "c", "from": {"id": 42}, "message": {"chat": {"id": -100500}},
          "data": f"pr:{env['pid']}:1:А"}
    asyncio.run(pt.handle_callback(cb))
    assert _status(env)[0] == ProspectStatus.CHOSEN


@pytest.mark.parametrize("tail", ["1:А", "skip"])
def test_кнопки_после_отправки_статус_не_меняют(env, tail):
    with env["factory"]() as s:
        p = s.get(Prospect, env["pid"])
        p.status, p.letters = ProspectStatus.SENT, {"sent": {"at": "2026-11-05T05:23:00+00:00"}}
        s.commit()
    cb = {"id": "c1", "data": f"pr:{env['pid']}:{tail}", "message": {"chat": {"id": int(ADMIN)}},
          "from": {"id": int(ADMIN)}}
    asyncio.run(pt.handle_callback(cb))
    assert _status(env)[0] == ProspectStatus.SENT
    assert "уже отправлено" in env["answers"][0]


def test_корень_не_дублируется_и_зацепки_без_номера_с_кнопками():
    """16.11: «Корень» печатался дважды; у зацепок без «n» не было кнопок."""
    from backend.db.models import Prospect
    from backend.services.prospect_telegram import build_summary
    p = Prospect(name="644 Авто", city="Балашиха", summary="Корень (гипотеза): цены «от».",
                 razbor={"root": "Гипотеза: цены «от»", "hooks": [{"title": "Цены от"}],
                         "approaches": [{"code": "А", "first_line": "x"}], "recommended": "А"})
    text, buttons = build_summary(p)
    assert text.count("Корень") == 1 and "1. Цены от" in text
    assert buttons[0][0]["text"] == "1+А"


def test_разбор_без_заходов_кнопки_с_А():
    from backend.db.models import Prospect
    from backend.services.prospect_telegram import build_summary
    _, buttons = build_summary(Prospect(name="СВ", summary="x", razbor={"hooks": [{"n": 1, "title": "Сроки"}]}))
    assert buttons[0][0]["text"] == "1+А"
