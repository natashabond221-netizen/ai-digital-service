from __future__ import annotations

from backend.db.models import ChatSession, ChatMessage


def test_chat_models_tablenames():
    assert ChatSession.__tablename__ == "chat_sessions"
    assert ChatMessage.__tablename__ == "chat_messages"
