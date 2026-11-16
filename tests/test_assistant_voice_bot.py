"""Ассистент, этап 2, в чате Михаила: текст и голос → граф, кнопки и «утверждаю» ответом.

Спека 2026-11-13 §6. «Утверждаю» засчитывается только кнопкой под планом или ответом
(reply) на сообщение плана — иначе голосовое «утверждаю» утвердило бы не то.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.assistant import graph
from backend.core.settings import settings
from backend.services import assistant_bot

ADMIN = "777"
TID = "1a2b3c4d-0000-4000-8000-000000000000"


@pytest.fixture(autouse=True)
def _on(monkeypatch):
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", ADMIN)
    monkeypatch.setattr(settings, "studio_telegram_bot_token", "studio-token")
    monkeypatch.setattr(settings, "assistant_enabled", True)


@pytest.fixture()
def g(monkeypatch):
    calls = {"text": [], "approve": [], "cancel": []}

    async def _handle(text, source="text", router=None):
        calls["text"].append((text, source))
        return {"task_id": TID, "reply": "Понял: найти «мебель» — Казань.", "approval": True}

    async def _approve(tid):
        calls["approve"].append(tid)
        return {"reply": "Понял: …\nЗапустил поиск."}

    monkeypatch.setattr(graph, "handle_text", _handle)
    monkeypatch.setattr(graph, "approve", _approve)
    monkeypatch.setattr(graph, "cancel", lambda tid: calls["cancel"].append(tid) or "Отменил")
    monkeypatch.setattr(assistant_bot, "find_waiting_task", lambda tag: TID if tag == "1a2b3c4d" else None)
    return calls


def _msg(text=None, chat=ADMIN, voice=None, reply_to=None):
    m = {"chat": {"id": int(chat)}, "from": {"id": int(chat)}, "message_id": 5}
    if text is not None:
        m["text"] = text
    if voice:
        m["voice"] = voice
    if reply_to:
        m["reply_to_message"] = {"message_id": 4, "text": reply_to}
    return {"message": m}


def _run(update):
    from backend.api.telegram import handle_update
    with patch("backend.services.assistant_bot.send_telegram_message", new=AsyncMock(return_value=True)) as spy, \
         patch("backend.services.assistant_bot._answer_callback", new=AsyncMock()):
        asyncio.run(handle_update(update))
    return spy


def test_команда_текстом_план_с_кнопками_и_меткой(g):
    spy = _run(_msg("найди 10 мебельных в Казани"))
    assert g["text"] == [("найди 10 мебельных в Казани", "text")]
    text, buttons = spy.await_args.args[1], spy.await_args.kwargs["buttons"]
    assert "задача 1a2b3c4d" in text
    assert [b["callback_data"] for b in buttons[0]] == [f"asst:ok:{TID}", f"asst:no:{TID}"]


def test_кнопка_утверждаю(g):
    cb = {"id": "c", "data": f"asst:ok:{TID}", "from": {"id": int(ADMIN)},
          "message": {"chat": {"id": int(ADMIN)}}}
    spy = _run({"callback_query": cb})
    assert g["approve"] == [TID] and "Запустил" in spy.await_args.args[1]


def test_кнопка_из_чужого_чата_не_утверждает(g):
    cb = {"id": "c", "data": f"asst:ok:{TID}", "from": {"id": 555}, "message": {"chat": {"id": 555}}}
    _run({"callback_query": cb})
    assert g["approve"] == []


def test_кнопка_отмена(g):
    cb = {"id": "c", "data": f"asst:no:{TID}", "from": {"id": int(ADMIN)},
          "message": {"chat": {"id": int(ADMIN)}}}
    _run({"callback_query": cb})
    assert g["cancel"] == [TID]


def test_утверждаю_ответом_на_план(g):
    _run(_msg("Утверждаю", reply_to="Понял: …\n(задача 1a2b3c4d)"))
    assert g["approve"] == [TID] and g["text"] == []


def test_утверждаю_не_ответом_ничего_не_запускает(g):
    spy = _run(_msg("утверждаю"))
    assert g["approve"] == [] and g["text"] == [] and "ответьте" in spy.await_args.args[1].lower()


def test_голосовое_распознаётся_и_идёт_в_граф(g, monkeypatch):
    async def _voice(file_id):
        assert file_id == "f1"
        return "найди десять мебельных в казани"
    monkeypatch.setattr(assistant_bot, "transcribe_voice", _voice)
    spy = _run(_msg(voice={"file_id": "f1", "duration": 6}))
    assert g["text"] == [("найди десять мебельных в казани", "voice")]
    assert spy.await_args.args[1].startswith("🎙 «найди десять мебельных в казани»")


def test_голос_утверждаю_ответом_на_план(g, monkeypatch):
    async def _voice(file_id):
        return "Утверждаю."
    monkeypatch.setattr(assistant_bot, "transcribe_voice", _voice)
    _run(_msg(voice={"file_id": "f1", "duration": 2}, reply_to="(задача 1a2b3c4d)"))
    assert g["approve"] == [TID]


def test_не_расслышал(g, monkeypatch):
    async def _voice(file_id):
        return None
    monkeypatch.setattr(assistant_bot, "transcribe_voice", _voice)
    spy = _run(_msg(voice={"file_id": "f1", "duration": 3}))
    assert g["text"] == [] and "не расслышал" in spy.await_args.args[1].lower()


def test_длинное_голосовое_не_качаем(g, monkeypatch):
    monkeypatch.setattr(assistant_bot, "transcribe_voice", AsyncMock())
    spy = _run(_msg(voice={"file_id": "f1", "duration": 400}))
    assistant_bot.transcribe_voice.assert_not_awaited()
    assert "длинн" in spy.await_args.args[1].lower()


def test_справка_по_слову(g):
    spy = _run(_msg("что ты умеешь"))
    assert g["text"] == [] and "найди" in spy.await_args.args[1].lower()


def test_флаг_выключен_как_раньше(g, monkeypatch):
    monkeypatch.setattr(settings, "assistant_enabled", False)
    _run(_msg("найди 10 мебельных"))
    assert g["text"] == []


def test_чужой_чат_граф_не_зовёт(g):
    _run(_msg("найди", chat="555"))
    assert g["text"] == []


def test_скачивание_и_распознавание_через_proxyapi(monkeypatch):
    """16.11: OpenRouter с прода — 403, голос идёт в Whisper ProxyAPI (ключ ProxyAPI, Bearer)."""
    import httpx
    monkeypatch.setattr(settings, "openrouter_api_key", "proxy-key")
    seen: dict = {}

    def tg(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/getFile"):
            assert req.url.params["file_id"] == "f1"
            return httpx.Response(200, json={"ok": True, "result": {"file_path": "voice/file_7.oga"}})
        assert req.url.path == "/file/botstudio-token/voice/file_7.oga"
        return httpx.Response(200, content=b"OGG")

    def proxy(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], req.read()
        return httpx.Response(200, json={"text": " найди мебельных "})

    monkeypatch.setattr(assistant_bot, "telegram_client",
                        lambda t: httpx.AsyncClient(transport=httpx.MockTransport(tg)))
    monkeypatch.setattr(assistant_bot, "_http", lambda t: httpx.AsyncClient(transport=httpx.MockTransport(proxy)))
    assert asyncio.run(assistant_bot.transcribe_voice("f1")) == "найди мебельных"
    assert seen["url"] == "https://api.proxyapi.ru/openai/v1/audio/transcriptions"
    assert seen["auth"] == "Bearer proxy-key"
    assert b'name="model"' in seen["body"] and b"whisper-1" in seen["body"] and b"OGG" in seen["body"]
    assert b'filename="voice.ogg"' in seen["body"]


def test_сбой_скачивания_это_не_расслышал(monkeypatch):
    import httpx
    monkeypatch.setattr(assistant_bot, "telegram_client",
                        lambda t: httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(502))))
    assert asyncio.run(assistant_bot.transcribe_voice("f1")) is None


def test_метка_находит_только_ждущую_задачу(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import backend.db.session as session_module
    from backend.db.models import AssistantTask, Base
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine)
    monkeypatch.setattr(session_module, "SessionLocal", f)
    with f() as s:
        wait = AssistantTask(source="text", raw_text="а", status="waiting_approval")
        done = AssistantTask(source="text", raw_text="б", status="done")
        s.add_all([wait, done])
        s.commit()
        wait_id, done_id = str(wait.id), str(done.id)
    assert assistant_bot.find_waiting_task(wait_id[:8]) == wait_id
    assert assistant_bot.find_waiting_task(done_id[:8]) is None


def test_кнопка_ниши_строит_план_с_утверждением(g, monkeypatch):
    calls = []

    async def _intent(intent, params, raw_text, source="button"):
        calls.append((intent, params))
        return {"task_id": TID, "reply": "Понял: найти «кухни на заказ» — Казань.", "approval": True}
    monkeypatch.setattr(graph, "handle_intent", _intent)
    monkeypatch.setattr(assistant_bot, "niche_from_job", lambda jid, i: ("кухни на заказ", ["Казань"]))
    cb = {"id": "c", "data": f"asst:nf:{TID}:0", "from": {"id": int(ADMIN)}, "message": {"chat": {"id": int(ADMIN)}}}
    spy = _run({"callback_query": cb})
    assert calls == [("find_companies", {"niche": "кухни на заказ", "cities": ["Казань"], "count": 30,
                                         "only_site": True, "research_after": 3})]
    assert "задача 1a2b3c4d" in spy.await_args.args[1]
    assert spy.await_args.kwargs["buttons"][0][0]["callback_data"] == f"asst:ok:{TID}"
    assert g["approve"] == []


def test_кнопка_ниши_берёт_нишу_из_итога_анализа(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import backend.db.session as session_module
    from backend.db.models import AssistantJob, Base
    engine = create_engine("sqlite:///:memory:", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine)
    monkeypatch.setattr(session_module, "SessionLocal", f)
    with f() as s:
        j = AssistantJob(kind="niches", status="done", args={"cities": ["Москва", "Казань"]},
                         result={"niches": [{"niche": "кухни", "query_2gis": "кухни на заказ"}]})
        s.add(j)
        s.commit()
        jid = str(j.id)
    assert assistant_bot.niche_from_job(jid, 0) == ("кухни на заказ", ["Москва", "Казань"])
    assert assistant_bot.niche_from_job(jid, 5) is None


def test_справка_про_вопросы_и_ниши(g):
    spy = _run(_msg("что ты умеешь"))
    assert "проанализируй ниши" in spy.await_args.args[1] and "спросите" in spy.await_args.args[1].lower()
