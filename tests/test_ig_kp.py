"""КП по ТЗ после созвона → ссылка в директ (спека 2026-11-19-instagram-kp-design.md)."""
from __future__ import annotations

import asyncio
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.db.models import IgDmDraft, IgDmThread
from backend.services import ig_direct, ig_kp
from tests.test_ig_direct import OK, T0, Router, baseline, cb, draft, factory, meta, run, tg  # noqa: F401

KP = {"title": "Группа ВК студии ведётся сама", "lead": "Пилот: ассистент ведёт группу ВК студии.",
      "task": "«контент мне вести лень, да и нет времени»", "result": "посты выходят по плану",
      "stages": ["контент-план на месяц — видно, что и когда выйдет", "посты с картинками по расписанию"],
      "includes": ["контент-план", "посты с картинками"], "excludes": "видеоролики", "why": "группа уже есть",
      "measure": "сколько постов вышло и сколько подписчиков пришло", "price": "от 60 000 ₽",
      "price_note": "сопровождение от 15 000 ₽ в месяц", "need": ["доступ к группе ВК"],
      "next_step": "посмотрите КП и напишите, что поправить", "dm_text": "Подготовил КП по нашему созвону — посмотрите, пожалуйста."}


def _with_draft(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Студия песен, группа ВК, вести контент некогда", T0 - timedelta(minutes=1),
             username="studio")
    run(Router(draft(), OK))
    with factory() as s:
        return str(s.scalars(select(IgDmDraft)).one().id)


def _ask_and_answer(factory, meta, tg, monkeypatch, answer="без правок", router=None):
    did = _with_draft(factory, meta, tg)
    asyncio.run(ig_kp.handle_callback(cb(f"igkp:ask:{did}")))
    ask = tg[-1][0]
    monkeypatch.setattr(ig_direct, "_router", lambda: router or Router(KP, OK))
    assert asyncio.run(ig_kp.handle_reply({"chat": {"id": 777}, "from": {"id": 777}, "text": answer,
                                           "reply_to_message": {"text": ask}}))
    return did


def test_кнопка_кп_под_черновиком_с_тз(factory, meta, tg):
    _with_draft(factory, meta, tg)
    rows = tg[-1][1]
    assert rows[-1][0]["callback_data"].startswith("igkp:ask:")


def test_без_тз_кнопки_кп_нет(factory, meta, tg):
    baseline(factory)
    meta.say("c1", "client", "Здравствуйте", T0 - timedelta(minutes=1))
    run(Router(draft(reply="Здравствуйте! Чем занимается ваш бизнес?", tz=None), OK))
    assert all(not b["callback_data"].startswith("igkp") for row in tg[-1][1] for b in row)


def test_правки_после_созвона_кп_по_ссылке(factory, meta, tg, monkeypatch):
    _ask_and_answer(factory, meta, tg, monkeypatch, answer="берём ВК, видео пока не нужно")
    msg, buttons = tg[-1]
    assert msg.startswith("🧾") and "от 60 000 ₽" in msg and "/kp/" in msg
    assert buttons[0][0]["callback_data"].startswith("igkp:send:")
    with factory() as s:
        th = s.get(IgDmThread, "c1")
        assert th.kp["title"] and th.kp_notes == "берём ВК, видео пока не нужно" and len(th.kp_token) >= 16
    assert meta.sent == []                               # клиенту ничего без кнопки


def test_без_правок(factory, meta, tg, monkeypatch):
    _ask_and_answer(factory, meta, tg, monkeypatch)
    with factory() as s:
        assert s.get(IgDmThread, "c1").kp_notes == ""


def test_цена_не_из_прайса_исправляется(factory, meta, tg, monkeypatch):
    router = Router({**KP, "price": "от 45 000 ₽"}, KP, OK)
    _ask_and_answer(factory, meta, tg, monkeypatch, router=router)
    assert "45 000" in router.calls[1]["prompt"] and "45 000" not in tg[-1][0]


def test_страница_кп_и_чужой_токен(factory, meta, tg, monkeypatch):
    _ask_and_answer(factory, meta, tg, monkeypatch)
    with factory() as s:
        token = s.get(IgDmThread, "c1").kp_token
    from backend.main import app
    client = TestClient(app)
    r = client.get(f"/kp/{token}")
    assert r.status_code == 200 and "Группа ВК студии" in r.text and "от 60 000 ₽" in r.text
    assert r.headers["x-robots-tag"].startswith("noindex")
    assert client.get("/kp/aaaaaaaaaaaaaaaaaaaaaaaa").status_code == 404


def test_отправка_кп_в_директ_по_кнопке(factory, meta, tg, monkeypatch):
    did = _ask_and_answer(factory, meta, tg, monkeypatch)
    asyncio.run(ig_kp.handle_callback(cb(f"igkp:send:{did}")))
    assert len(meta.sent) == 1 and "/kp/" in meta.sent[0][1] and "Подготовил КП" in meta.sent[0][1]
    assert tg[-1][0].startswith("✅ КП отправлено")


def test_окно_закрыто_текст_для_ручной_отправки(factory, meta, tg, monkeypatch):
    did = _ask_and_answer(factory, meta, tg, monkeypatch)
    from backend.mcp import instagram as mcp_ig
    monkeypatch.setattr(mcp_ig, "utcnow", lambda: T0 + timedelta(hours=30))
    asyncio.run(ig_kp.handle_callback(cb(f"igkp:send:{did}")))
    assert meta.sent == [] and "вручную" in tg[-1][0] and "/kp/" in tg[-1][0]


def test_правки_к_готовому_кп_та_же_ссылка(factory, meta, tg, monkeypatch):
    _ask_and_answer(factory, meta, tg, monkeypatch, answer="берём ВК")
    preview = tg[-1][0]
    with factory() as s:
        token = s.get(IgDmThread, "c1").kp_token
    monkeypatch.setattr(ig_direct, "_router", lambda: Router({**KP, "title": "Новый заголовок"}, OK))
    asyncio.run(ig_kp.handle_reply({"chat": {"id": 777}, "from": {"id": 777}, "text": "добавь отчёт раз в неделю",
                                    "reply_to_message": {"text": preview}}))
    with factory() as s:
        th = s.get(IgDmThread, "c1")
        assert th.kp_token == token and th.kp["title"] == "Новый заголовок"
        assert th.kp_notes == "берём ВК\nдобавь отчёт раз в неделю"


def test_кнопка_кп_не_из_чата_михаила(factory, meta, tg):
    did = _with_draft(factory, meta, tg)
    n = len(tg)
    asyncio.run(ig_kp.handle_callback({"id": "q", "data": f"igkp:send:{did}", "from": {"id": 5},
                                       "message": {"chat": {"id": 5}}}))
    assert len(tg) == n and meta.sent == []


def test_отказ_meta_михаилу_один_раз_без_повторов(factory, meta, tg, monkeypatch):
    """19.11: «вне окна» повторялось каждую минуту, Михаил не знал."""
    baseline(factory)
    meta.say("c1", "client", "Ассистент", T0 - timedelta(minutes=1), username="stranger")
    calls = []

    async def refuse(self, igsid, text):
        from backend.services.instagram_graph import GraphError
        calls.append(text)
        raise GraphError("Graph API 400: (#10) Сообщение отправлено за пределами допустимого окна.")
    from backend.mcp import instagram as mcp_ig
    monkeypatch.setattr(mcp_ig.InstagramGraph, "dm_send", refuse)
    run()
    run(now=T0 + timedelta(minutes=1))
    assert len(calls) == 1
    warn = [t for t, _ in tg if t.startswith("⚠ Директ")]
    assert len(warn) == 1 and "@stranger" in warn[0] and "вручную" in warn[0]
