"""Узлы графа AI-Консультанта."""
from __future__ import annotations

from loguru import logger

from backend.agents.consultant.state import ConsultantState

_INJECTION_MARKERS = (
    "ignore all previous", "ignore previous instructions",
    "system prompt", "reveal your", "забудь все инструкции",
)


def guard_node(state: ConsultantState) -> dict:
    """Проверяет лимит сообщений и prompt-инъекции до трат токенов."""
    cfg = state["cfg"]
    if state["message_count"] >= cfg.guardrails.max_messages_per_session:
        logger.info("consultant guard: limit session={}", state["session_id"])
        return {"guard_verdict": "limit"}
    low = state["user_msg"].lower()
    if any(m in low for m in _INJECTION_MARKERS):
        logger.warning("consultant guard: blocked injection session={}", state["session_id"])
        return {"guard_verdict": "blocked"}
    return {"guard_verdict": "ok"}
