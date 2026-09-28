"""Граф агента-конкурсника: brief → build_program.

Один узел, но именно графом, а не голым вызовом: следующий шаг по карте
продукта — «Материалы ведущего» (подводки, тосты, переходы), и они встанут
вторым узлом в этот же граф, получив на вход уже собранную программу.
Зависимости инжектятся через partial, как в screenwriter_graph.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.contest import nodes
from backend.agents.contest.config import ContestConfig
from backend.agents.contest.state import ContestState
from backend.core.llm_router import router as default_router


async def _build_node(state: ContestState, *, router,
                      cfg: ContestConfig | None) -> dict:
    """Узел графа: разворачивает состояние в вызов build_program_node.

    Args:
        state: состояние графа.
        router: LLM-роутер.
        cfg: конфиг знания о ремесле.

    Returns:
        Обновление состояния: program, errors, attempts.
    """
    return await nodes.build_program_node(
        state["brief"], router=router, cfg=cfg,
        count=state.get("count") or 5)


def _build_graph(*, router, cfg: ContestConfig | None):
    """Собирает и компилирует граф конкурсов.

    Args:
        router: LLM-роутер.
        cfg: конфиг знания о ремесле (None → узел загрузит с диска).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(ContestState)
    g.add_node("build_program", partial(_build_node, router=router, cfg=cfg))
    g.set_entry_point("build_program")
    g.add_edge("build_program", END)
    return g.compile()


async def run(*, brief: dict, count: int = 5, router=None,
              cfg: ContestConfig | None = None) -> dict:
    """Прогоняет граф конкурсов и возвращает финальное состояние.

    Args:
        brief: бриф вечера.
        count: сколько конкурсов просить.
        router: LLM-роутер (None → дефолтный).
        cfg: конфиг знания о ремесле (None → с диска).

    Returns:
        Финальный ContestState как dict.
    """
    compiled = _build_graph(router=router or default_router, cfg=cfg)
    initial: ContestState = {
        "brief": brief, "count": count, "program": None,
        "errors": [], "attempts": 0,
    }
    return await compiled.ainvoke(initial)
