"""Посты Instagram в чате Михаила: кнопки, фоновая публикация, правка подписи (спека 2026-11-18)."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import Base, IgPost
from backend.services import ig_telegram
from tests.conftest import register_sqlite_json_merge

ADMIN = "555"


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", f)
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", ADMIN)
    sent, answers, published = [], [], []

    async def send(chat, text, buttons=None, **kw):
        sent.append({"chat": chat, "text": text, "buttons": buttons})
        return True

    async def answer(cb_id, text):
        answers.append(text)

    async def call_tool(name, args):
        published.append(args["post_id"])
        return {"permalink": "https://www.instagram.com/p/x/"}

    monkeypatch.setattr(ig_telegram, "send_telegram_message", send)
    monkeypatch.setattr(ig_telegram, "_answer_callback", answer)
    monkeypatch.setattr(ig_telegram.mcp_ig, "call_tool", call_tool)
    return f, sent, answers, published


def _post(f, status="draft", kind="carousel") -> str:
    with f() as s:
        p = IgPost(kind=kind, caption="Старая подпись #тег", status=status, collaborators=["ai_digital_service_1.0"],
                   media=[{"url": "https://files.example.ru/a/1.mp4", "type": "video"}, {"url": "https://files.example.ru/a/2.jpg", "type": "image"}])
        s.add(p)
        s.commit()
        return str(p.id)


def _cb(data, chat=ADMIN):
    return {"id": "cb1", "from": {"id": chat}, "message": {"chat": {"id": chat}}, "data": data}


async def _press(data, chat=ADMIN):
    await ig_telegram.handle_ig_callback(_cb(data, chat))
    await asyncio.gather(*list(ig_telegram._tasks))


def test_превью_с_файлами_подписью_и_кнопками(env):
    f, sent, _, _ = env
    pid = _post(f)
    assert asyncio.run(ig_telegram.send_draft(pid))
    msg = sent[0]
    assert msg["chat"] == ADMIN
    assert f"ig {pid[:8]}" in msg["text"] and "Карусель, 2 слайдов" in msg["text"]
    assert "https://files.example.ru/a/1.mp4" in msg["text"]
    assert "Старая подпись #тег" in msg["text"] and "@ai_digital_service_1.0" in msg["text"]
    assert msg["buttons"][0][0]["callback_data"] == f"ig:pub:{pid}"


def test_кнопка_публикует_и_присылает_ссылку(env):
    f, sent, answers, published = env
    pid = _post(f)
    asyncio.run(_press(f"ig:pub:{pid}"))
    assert published == [pid]
    assert answers == ["Публикую — до пары минут"]
    assert sent[-1]["text"] == "✅ Опубликовано: https://www.instagram.com/p/x/"
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).status == "approved"   # дальше статус ведёт MCP


def test_кнопка_из_чужого_чата_ничего_не_делает(env):
    f, _, answers, published = env
    pid = _post(f)
    asyncio.run(_press(f"ig:pub:{pid}", chat="999"))
    assert published == [] and answers == ["Нет доступа"]
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).status == "draft"


@pytest.mark.parametrize("status", ["published", "cancelled", "publishing", "approved"])
def test_повторное_нажатие_не_публикует(env, status):
    f, _, answers, published = env
    pid = _post(f, status=status)
    asyncio.run(_press(f"ig:pub:{pid}"))
    assert published == [] and "уже" in answers[0]


def test_отмена(env):
    f, _, answers, published = env
    pid = _post(f)
    asyncio.run(_press(f"ig:no:{pid}"))
    assert published == [] and answers == ["Отменил"]
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).status == "cancelled"


def test_отказ_instagram_с_кнопкой_ещё_раз(env, monkeypatch):
    f, sent, _, _ = env

    async def fail(name, args):
        raise ig_telegram.mcp_ig.ToolFailed("Graph API 400: Видео слишком длинное")
    monkeypatch.setattr(ig_telegram.mcp_ig, "call_tool", fail)
    pid = _post(f)
    asyncio.run(_press(f"ig:pub:{pid}"))
    assert "Видео слишком длинное" in sent[-1]["text"]
    assert sent[-1]["buttons"][0][0]["text"] == "🔁 Ещё раз"


def _reply(pid, text):
    return {"chat": {"id": ADMIN}, "text": text,
            "reply_to_message": {"text": f"📸 Пост в Instagram на одобрение — Рилс (ig {pid[:8]})\n..."}}


def test_ответ_на_превью_меняет_подпись(env):
    f, sent, _, _ = env
    pid = _post(f)
    assert asyncio.run(ig_telegram.handle_caption_reply(_reply(pid, "Новая подпись #ии")))
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).caption == "Новая подпись #ии"
    assert "Новая подпись #ии" in sent[-1]["text"] and sent[-1]["buttons"]


def test_подпись_опубликованного_не_меняется(env):
    f, sent, _, _ = env
    pid = _post(f, status="published")
    assert asyncio.run(ig_telegram.handle_caption_reply(_reply(pid, "Новая")))
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).caption == "Старая подпись #тег"
    assert "уже опубликован" in sent[-1]["text"]


def test_длинная_подпись_отклоняется(env):
    f, sent, _, _ = env
    pid = _post(f)
    asyncio.run(ig_telegram.handle_caption_reply(_reply(pid, "я" * 2201)))
    with f() as s:
        assert s.get(IgPost, uuid.UUID(pid)).caption == "Старая подпись #тег"
    assert "2200" in sent[-1]["text"]


def test_обычный_ответ_не_перехватывается(env):
    assert not asyncio.run(ig_telegram.handle_caption_reply(
        {"chat": {"id": ADMIN}, "text": "утверждаю", "reply_to_message": {"text": "План (задача abcdef12)"}}))
    assert not asyncio.run(ig_telegram.handle_caption_reply({"chat": {"id": ADMIN}, "text": "отчёт"}))
