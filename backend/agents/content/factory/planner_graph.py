"""Граф Планёра (Граф A): load_feedback → plan_week → persist_plan.

Зависимости инъектируются через functools.partial (паттерн content/graph.py).
router/session_factory подменяемы в тестах.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import planner_nodes as nodes
from backend.agents.content.factory.planner_state import PlannerState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф Планёра из 3 узлов.

    Args:
        router: LLM-роутер для plan_week.
        session_factory: фабрика синхронной сессии для load_feedback/persist_plan.

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(PlannerState)
    g.add_node("load_feedback", partial(nodes.load_feedback_node, session_factory=session_factory))
    g.add_node("plan_week", partial(nodes.plan_week_node, router=router))
    g.add_node("persist_plan", partial(nodes.persist_plan_node, session_factory=session_factory))
    g.set_entry_point("load_feedback")
    g.add_edge("load_feedback", "plan_week")
    g.add_edge("plan_week", "persist_plan")
    g.add_edge("persist_plan", END)
    return g.compile()


async def run(*, niche: str, router=None, session_factory=None) -> dict:
    """Прогоняет граф Планёра один раз и возвращает финальный state.

    Args:
        niche: ниша/тема для планирования.
        router: LLM-роутер (None → дефолтный синглтон).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный PlannerState как dict (содержит plan_ids).
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: PlannerState = {
        "niche": niche, "feedback_summary": "",
        "topics": [], "plan_ids": [], "errors": [],
    }
    return await compiled.ainvoke(initial)
