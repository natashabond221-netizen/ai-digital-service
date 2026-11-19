"""Бот Михаила по темам группы-форума (спека docs/superpowers/specs/2026-11-19-bot-topics-design.md).

Рабочий чат — группа ASSISTANT_CHAT_ID (пусто — личный чат Михаила, как раньше, без тем).
Тема сообщения: тема входящего апдейта (ответ туда, откуда спросили) → тема источника
(`topic=` у отправки) → «Ассистент». Темы бот создаёт сам и держит их id в базе.
Клиентские чаты бота Студии не трогаются: тема ставится только для рабочего чата.
"""
from __future__ import annotations

import contextvars
from typing import Any

from loguru import logger

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import TgTopic

TOPICS = {
    "exchange": ("🧾 Биржи", "заказы FL.ru и Kwork, отклики, ТЗ файлом"),
    "cold": ("📨 Холодные", "ниши, разборы, зацепки, письма, ответы заказчиков"),
    "instagram": ("📸 Instagram", "директ, ТЗ и КП, посты на одобрение"),
    "assistant": ("🤖 Ассистент", "команды голосом и текстом, отчёты, звонки, всё прочее"),
}
DEFAULT = "assistant"

# Тема входящего апдейта (message_thread_id): ответ на кнопку или команду — в ту же тему.
incoming: contextvars.ContextVar[int | None] = contextvars.ContextVar("tg_incoming_thread", default=None)
_failed: set[str] = set()   # темы, которые не удалось создать (предупредили один раз)


def mikhail_id() -> str:
    """id Михаила в Telegram (= id его личного чата с ботом)."""
    return str(settings.alerts_telegram_chat_id or "")


def work_chat() -> str:
    """Куда бот пишет Михаилу: группа с темами или, если не настроена, личный чат."""
    return str(settings.assistant_chat_id or settings.alerts_telegram_chat_id or "")


def is_mikhail(from_id: Any, chat_id: Any) -> bool:
    """Нажал/написал Михаил и в рабочем (или своём личном) чате.

    В группе «чат = рабочий» мало — кнопку мог бы нажать любой участник; поэтому отправитель обязателен.
    """
    me = mikhail_id()
    if me.startswith("-"):   # служебный чат — группа (старый вариант): отправителя не знаем, сверяем чат
        return str(chat_id or "") in (work_chat(), me) or str(from_id or "") == me
    return bool(me) and str(from_id or "") == me and str(chat_id or me) in (work_chat(), me)


def group_mode() -> bool:
    return bool(settings.assistant_chat_id)


async def thread_for(chat_id: Any, topic: str | None) -> int | None:
    """message_thread_id для отправки в `chat_id` или None (не группа с темами / не рабочий чат)."""
    if not group_mode() or str(chat_id) != work_chat():
        return None
    if incoming.get() is not None:
        return incoming.get()
    key = topic if topic in TOPICS else DEFAULT
    with session_module.SessionLocal() as db:
        row = db.get(TgTopic, {"chat_id": work_chat(), "key": key})
        if row is not None:
            return row.thread_id
    return await _create_all(key)


async def _create_all(want: str) -> int | None:
    """Создаёт недостающие темы (все сразу — Михаил видит структуру) и возвращает id нужной."""
    from backend.services.notify import create_forum_topic, send_telegram_message
    chat = work_chat()
    for key, (name, about) in TOPICS.items():
        with session_module.SessionLocal() as db:
            if db.get(TgTopic, {"chat_id": chat, "key": key}) is not None:
                continue
        thread = await create_forum_topic(chat, name)
        if thread is None:
            if key not in _failed:
                _failed.add(key)
                logger.warning("темы: «{}» не создана — пишу в группу без темы", name)
            continue
        with session_module.SessionLocal() as db:
            db.add(TgTopic(chat_id=chat, key=key, thread_id=thread))
            db.commit()
        token = incoming.set(thread)   # «тема готова» — внутрь самой темы
        try:
            await send_telegram_message(chat, f"{name} — тема готова. Сюда: {about}.")
        finally:
            incoming.reset(token)
    with session_module.SessionLocal() as db:
        row = db.get(TgTopic, {"chat_id": chat, "key": want})
        return row.thread_id if row else None
