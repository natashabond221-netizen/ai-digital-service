"""Узлы графа AI-Консультанта."""
from __future__ import annotations

from loguru import logger

from backend.agents.consultant.prompt import build_system_prompt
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
    """Помечает тёплый/горячий лид для уведомления оператору.

    И hot_lead (спросил цену/сроки), и wants_contact (явно просит связаться) —
    повод дёрнуть оператора: клиент готов к разговору.
    """
    return {"is_hot_lead": state["intent"] in ("hot_lead", "wants_contact")}


async def respond_node(state: ConsultantState, router) -> dict:
    """Генерирует ответ через LLMRouter с graceful fallback.

    Args:
        state: состояние графа.
        router: объект с async-методом acomplete(...).
    """
    cfg = state["cfg"]
    if state["guard_verdict"] == "limit":
        return {"reply": f"Мы хорошо поговорили! Чтобы продолжить предметно — {cfg.cta.primary}."}
    if state["guard_verdict"] == "blocked":
        return {"reply": cfg.guardrails.off_topic_redirect}

    history = "\n".join(f"{m['role']}: {m['content']}" for m in state["messages"])
    prompt = f"{history}\nuser: {state['user_msg']}" if history else state["user_msg"]
    system = build_system_prompt(cfg, state.get("returning_summary"))
    try:
        reply = await router.acomplete(
            prompt=prompt,
            task_type="consultant",
            system_prompt=system,
            temperature=0.6,
            # 500 токенов ≈ 1200 символов на русском — длинный ответ обрывался
            # на полуслове (клиент видел «...Решение:» и пустоту). 800 даёт
            # запас дописать мысль. Стиль ответа (коротко, 1 ниша за раз)
            # держим в промпте, не лимитом.
            max_tokens=800,
            raise_on_exhausted=True,
            metadata={"session_id": state["session_id"], "task": "consultant"},
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("consultant respond LLM упал session={}: {!r}", state["session_id"], exc)
        return {"reply": cfg.guardrails.error_fallback}
    return {"reply": reply}
