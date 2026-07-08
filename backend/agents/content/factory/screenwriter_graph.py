"""Граф Сценариста: load_brief → write_scripts → persist_scripts.

Заканчивается на «3 черновика в БД». Выбор/правка/лирика/запуск Режиссёра —
оркестрация в API-слое, НЕ узлы графа.
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import screenwriter_nodes as nodes
from backend.agents.content.factory.screenwriter_state import ScreenwriterState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф Сценариста из 3 узлов.

    Args:
        router: LLM-роутер для write_scripts.
        session_factory: фабрика сессии для persist_scripts.

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(ScreenwriterState)
    g.add_node("load_brief", nodes.load_brief_node)
    g.add_node("write_scripts", partial(nodes.write_scripts_node, router=router))
    g.add_node("persist_scripts", partial(nodes.persist_scripts_node, session_factory=session_factory))
    g.set_entry_point("load_brief")
    g.add_edge("load_brief", "write_scripts")
    g.add_edge("write_scripts", "persist_scripts")
    g.add_edge("persist_scripts", END)
    return g.compile()


async def run(
    *, mode: str, topic: str, aspect_ratio: str = "", icp_pain: str | None = None,
    router=None, session_factory=None,
) -> dict:
    """Прогоняет граф Сценариста и возвращает финальный state.

    Args:
        mode: режим из реестра.
        topic: тема/бриф.
        aspect_ratio: ориентация ("" → дефолт режима).
        icp_pain: боль ниши из ICP (sales_reels) или None.
        router: LLM-роутер (None → дефолт).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный ScreenwriterState как dict (variant_group, scripts).
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: ScreenwriterState = {
        "mode": mode, "topic": topic, "aspect_ratio": aspect_ratio,
        "icp_pain": icp_pain, "scripts": [], "errors": [], "variant_group": "",
        "script_ids": [],
    }
    return await compiled.ainvoke(initial)
