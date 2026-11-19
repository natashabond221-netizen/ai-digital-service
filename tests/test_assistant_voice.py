"""Ответы ассистента голосом (этап 4, блок Б): по умолчанию текст; включено — суть до 300 знаков
голосовым; потолок знаков в сутки МСК; сбой ElevenLabs — остаётся текст. Платных вызовов в тестах нет.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.agents.assistant import graph
from backend.core.settings import settings
from backend.db.models import AssistantStep, AssistantTask, Base
from backend.services import assistant_voice as av
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def f(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    fac = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", fac)
    monkeypatch.setattr(settings, "assistant_voice_daily_chars", 1000)
    return fac


@pytest.fixture()
def tg(monkeypatch):
    """Подмена синтеза, sendVoice и sendMessage: что ушло Михаилу."""
    out = {"voice": [], "text": [], "synth": []}

    def fake_synth(text):
        out["synth"].append(text)
        return b"OggS-fake"

    async def fake_voice(chat, ogg):
        out["voice"].append((chat, ogg))

    async def fake_text(chat, text, **kw):
        out["text"].append(text)
        return True
    monkeypatch.setattr(av, "_synthesize_ogg", fake_synth)
    monkeypatch.setattr(av, "_send_voice", fake_voice)
    import backend.services.notify as notify
    monkeypatch.setattr(notify, "send_telegram_message", fake_text)
    return out


def _task(f):
    with f() as s:
        t = AssistantTask(source="text", raw_text="как дела")
        s.add(t)
        s.commit()
        return str(t.id)


def _voice_steps(f):
    with f() as s:
        return s.scalars(select(AssistantStep).where(AssistantStep.node == "voice")).all()


def test_суть_ответа_для_озвучки():
    reply = ("Понял: отчёт за 7 дн.\nПисем отправлено 5, ответил один — Рондо. Остальные молчат. "
             "Третье предложение не озвучиваем. https://app.aidigitalservice.ru/ 📊")
    assert av.speech_text(reply) == "Писем отправлено 5, ответил один — Рондо. Остальные молчат."
    long = "слово " * 100
    s = av.speech_text(long)
    assert len(s) <= av.MAX_SPEECH + 1 and s.endswith("…")


def test_по_умолчанию_только_текст(f, tg):
    asyncio.run(av.maybe_send_voice("1", _task(f), "Всё хорошо."))
    assert tg["voice"] == [] and tg["synth"] == [] and _voice_steps(f) == []


def test_включено_голос_и_шаг_в_журнале(f, tg):
    with f() as s:
        av.set_voice(s, True)
    asyncio.run(av.maybe_send_voice("1", _task(f), "Понял вопрос.\nВсё хорошо. Писем 5."))
    assert tg["synth"] == ["Всё хорошо. Писем 5."] and tg["voice"] == [("1", b"OggS-fake")]
    (step,) = _voice_steps(f)
    assert step.output == {"chars": 20} and step.cost_usd > 0


def test_потолок_в_сутки_и_одно_предупреждение(f, tg, monkeypatch):
    monkeypatch.setattr(settings, "assistant_voice_daily_chars", 30)
    with f() as s:
        av.set_voice(s, True)
    tid = _task(f)
    asyncio.run(av.maybe_send_voice("1", tid, "Первый ответ голосом."))        # 21 знак — влезает
    asyncio.run(av.maybe_send_voice("1", tid, "Второй ответ уже не влезет."))
    asyncio.run(av.maybe_send_voice("1", tid, "Третий тоже."))
    assert len(tg["voice"]) == 1 and tg["text"] == [av.LIMIT_NOTE]


def test_вчерашние_знаки_не_считаются(f):
    tid = _task(f)
    import uuid
    with f() as s:
        s.add(AssistantStep(task_id=uuid.UUID(tid), n=1, node="voice", output={"chars": 900},
                            at=datetime.now(timezone.utc) - timedelta(days=2)))
        s.commit()
        assert av.chars_today(s, datetime.now(timezone.utc)) == (0, False)


def test_сбой_elevenlabs_молча_остаётся_текст(f, tg, monkeypatch):
    with f() as s:
        av.set_voice(s, True)

    def boom(text):
        raise RuntimeError("ElevenLabs недоступен")
    monkeypatch.setattr(av, "_synthesize_ogg", boom)
    asyncio.run(av.maybe_send_voice("1", _task(f), "Всё хорошо."))
    (step,) = _voice_steps(f)
    assert tg["voice"] == [] and tg["text"] == [] and "недоступен" in step.error and step.output == {"chars": 0}


def test_команда_отвечай_голосом(f):
    from tests.test_assistant_graph import FakeRouter
    out = asyncio.run(graph.handle_text("отвечай голосом", router=FakeRouter({"intent": "voice", "params": {"on": True}})))
    assert out["reply"].startswith("Понял: отвечать голосом.") and "1000 знаков" in out["reply"]
    with f() as s:
        assert av.voice_on(s)
    asyncio.run(graph.handle_text("отвечай текстом", router=FakeRouter({"intent": "voice", "params": {"on": False}})))
    with f() as s:
        assert not av.voice_on(s)


def test_бот_озвучивает_ответ_но_не_план(f, monkeypatch):
    from backend.services import assistant_bot
    said = []

    async def fake_voice(chat, task_id, reply):
        said.append(reply)

    async def fake_send(*a, **kw):
        return True
    monkeypatch.setattr(av, "maybe_send_voice", fake_voice)
    monkeypatch.setattr(assistant_bot, "send_telegram_message", fake_send)
    monkeypatch.setattr(assistant_bot, "admin_chat", lambda: "7")
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", "7")   # tg_topics.is_mikhail
    monkeypatch.setattr(settings, "assistant_enabled", True)
    answers = [{"task_id": "t1", "reply": "Ответ.", "approval": False},
               {"task_id": "t2", "reply": "План с ценой", "approval": True}]

    async def fake_handle(text, source="text"):
        return answers.pop(0)
    monkeypatch.setattr(assistant_bot.graph, "handle_text", fake_handle)
    for text in ("что нового", "найди 10 мебельных"):
        asyncio.run(assistant_bot.handle_admin_message({"chat": {"id": 7}, "from": {"id": 7}, "text": text}))
    assert said == ["Ответ."]


def test_mp3_в_ogg_opus_настоящим_ffmpeg(monkeypatch):
    """sendVoice принимает только OGG/Opus: проверяем конвертацию без сети (mp3 даёт сам ffmpeg)."""
    import subprocess

    import backend.services.elevenlabs_client as el

    class FakeClient:
        def synthesize(self, text, dest):
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=1", dest], check=True)
            return dest
    got = {}
    monkeypatch.setattr(el.ElevenLabsClient, "from_env", classmethod(lambda cls, **kw: got.update(kw) or FakeClient()))
    monkeypatch.setattr(settings, "assistant_voice_id", "assistant-voice")
    ogg = av._synthesize_ogg("Проверка.")
    assert ogg[:4] == b"OggS" and b"OpusHead" in ogg[:200]
    assert got == {"voice_id": "assistant-voice"}
