"""Сборка LangGraph-графа AI-Консультанта + публичная run_turn."""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.consultant.config import load_tenant_config
from backend.agents.consultant.nodes import (
    classify_node, escalate_node, guard_node, respond_node,
)
from backend.agents.consultant.state import ConsultantState
from backend.core.llm_router import LLMRouter


def _build_graph(router):
    g = StateGraph(ConsultantState)
    g.add_node("guard", guard_node)
    g.add_node("classify", classify_node)
    g.add_node("escalate", escalate_node)
    g.add_node("respond", partial(respond_node, router=router))
    g.set_entry_point("guard")
    g.add_conditional_edges(
        "guard",
        lambda s: "respond" if s["guard_verdict"] != "ok" else "classify",
        {"respond": "respond", "classify": "classify"},
    )
    g.add_edge("classify", "escalate")
    g.add_edge("escalate", "respond")
    g.add_edge("respond", END)
    return g.compile()


async def run_turn(
    *, session_id: str, tenant_id: str, user_msg: str, messages: list[dict],
    returning_summary: str | None, lead_id: str | None, message_count: int, router=None,
) -> dict:
    """Прогоняет один ход диалога через граф.

    Args:
        session_id: идентификатор сессии.
        tenant_id: идентификатор тенанта (имя YAML-конфига без расширения).
        user_msg: текущее сообщение пользователя.
        messages: история диалога [{"role": ..., "content": ...}].
        returning_summary: краткое резюме предыдущих сессий или None.
        lead_id: идентификатор лида в БД или None.
        message_count: количество сообщений в текущей сессии.
        router: объект с async-методом acomplete(...). Если None — создаётся LLMRouter().

    Returns:
        {"reply": str, "intent": str, "is_hot_lead": bool}.
    """
    router = router or LLMRouter()
    cfg = load_tenant_config(tenant_id)
    graph = _build_graph(router)
    init: ConsultantState = {
        "session_id": session_id,
        "tenant_id": tenant_id,
        "messages": messages,
        "returning_summary": returning_summary,
        "user_msg": user_msg,
        "intent": "",
        "reply": "",
        "is_hot_lead": False,
        "guard_verdict": "",
        "lead_id": lead_id,
        "cfg": cfg,
        "message_count": message_count,
    }
    final = await graph.ainvoke(init)
    return {
        "reply": final["reply"],
        "intent": final.get("intent", ""),
        "is_hot_lead": final["is_hot_lead"],
    }
