"""Бот ассистента в чате Михаила: отвечает, что умеет, отчёт по слову, всё — одним ботом.

14.11 Михаил написал боту «что ты умеешь» — тишина: на этапе 1 разговорной части не было,
а сообщения ассистента шли от двух разных ботов (разборы — бот Студии, «Письмо готово» и
отчёт — бот алертов). Теперь всё — ботом Студии в чат Михаила, и бот отвечает.
"""
from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from backend.core.settings import settings

ADMIN = "777"


@pytest.fixture(autouse=True)
def _admin(monkeypatch):
    monkeypatch.setattr(settings, "alerts_telegram_chat_id", ADMIN)
    monkeypatch.setattr(settings, "studio_telegram_bot_token", "studio-token")


def _update(text=None, chat=ADMIN, voice=False):
    msg = {"chat": {"id": int(chat)}, "from": {"id": int(chat)}}
    if text is not None:
        msg["text"] = text
    if voice:
        msg["voice"] = {"file_id": "x", "duration": 5}
    return {"message": msg}


def _run(update):
    from backend.api.telegram import handle_update
    with patch("backend.services.assistant_bot.send_telegram_message",
               new=AsyncMock(return_value=True)) as spy:
        asyncio.run(handle_update(update))
    return spy


def test_что_умеешь_бот_отвечает_михаилу():
    spy = _run(_update("что ты умеешь"))
    chat, text = spy.await_args.args[:2]
    assert chat == ADMIN and "отчёт" in text and "1+А" in text


def test_отчёт_по_слову(monkeypatch):
    monkeypatch.setattr("backend.services.assistant_bot.build_morning_report", lambda db, day: "☀️ ОТЧЁТ")
    monkeypatch.setattr("backend.services.assistant_bot.SessionLocal", lambda: _NullSession())
    spy = _run(_update("Что за вчера?"))
    assert spy.await_args.args[1] == "☀️ ОТЧЁТ"


def test_голосовое_пока_нет_но_бот_говорит_об_этом():
    spy = _run(_update(voice=True))
    assert "голос" in spy.await_args.args[1].lower()


def test_чужой_чат_по_прежнему_без_ответа():
    spy = _run(_update("привет", chat="555"))
    spy.assert_not_awaited()


def test_уведомления_ассистента_ботом_студии_в_чат_михаила():
    from backend.services.assistant_bot import notify_mikhail
    with patch("backend.services.assistant_bot.send_telegram_message",
               new=AsyncMock(return_value=True)) as msg, \
         patch("backend.services.assistant_bot.send_telegram_alert", new=AsyncMock()) as alert:
        asyncio.run(notify_mikhail("✍️ Письмо готово"))
    assert msg.await_args.args[:2] == (ADMIN, "✍️ Письмо готово")
    alert.assert_not_awaited()


def test_без_бота_студии_уведомление_уходит_алертом(monkeypatch):
    monkeypatch.setattr(settings, "studio_telegram_bot_token", None)
    monkeypatch.setattr(settings, "alerts_telegram_bot_token", None)
    from backend.services.assistant_bot import notify_mikhail
    with patch("backend.services.assistant_bot.send_telegram_message",
               new=AsyncMock(return_value=False)), \
         patch("backend.services.assistant_bot.send_telegram_alert", new=AsyncMock()) as alert:
        asyncio.run(notify_mikhail("текст"))
    alert.assert_awaited_once()


class _NullSession:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False
