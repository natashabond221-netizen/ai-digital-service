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


def classify_node(state: ConsultantState) -> dict:
    """Определяет интент сообщения эвристикой по ключевым словам (без LLM)."""
    low = state["user_msg"].lower()
    for sig in state["cfg"].cta.hot_lead_signal:
        if sig.lower() in low:
            return {"intent": "hot_lead"}
    if any(w in low for w in ("цена", "стоит", "сколько", "срок", "когда")):
        return {"intent": "hot_lead"}
    if any(p.name.lower() in low for p in state["cfg"].knowledge.products):
        return {"intent": "product"}
    if any(w in low for w in ("заявк", "контакт", "связ", "позвон")):
        return {"intent": "wants_contact"}
    return {"intent": "product"}


def escalate_node(state: ConsultantState) -> dict:
    """Помечает горячий лид для последующего уведомления оператору."""
    return {"is_hot_lead": state["intent"] == "hot_lead"}
