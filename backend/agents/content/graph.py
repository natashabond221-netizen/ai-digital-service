"""Сборка LangGraph-графа агента-контентщика + публичная run().

Поток линейный: select_topic → generate_text → generate_image →
generate_video → persist_draft. Зависимости узлов инъектируются через
functools.partial (паттерн consultant/graph.py). client/router/session_factory
можно подменить в тестах.
"""
from __future__ import annotations

import os
from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content import config, nodes
from backend.agents.content.state import ContentState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session
from backend.services.kie_client import KieClient


def _load_kie_client() -> KieClient:
    """Создаёт KieClient из переменных окружения.

    Returns:
        Настроенный KieClient.
    """
    return KieClient(base_url=config.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


def _build_graph(*, client, router, session_factory):
    """Собирает и компилирует StateGraph из 5 узлов.

    Args:
        client: KieClient для узлов generate_image / generate_video.
        router: LLM-роутер для узла generate_text.
        session_factory: фабрика синхронной сессии для select_topic / persist_draft.

    Returns:
        Скомпилированный граф (CompiledGraph).
    """
    g = StateGraph(ContentState)
    g.add_node("select_topic", partial(nodes.select_topic_node, session_factory=session_factory))
    g.add_node("generate_text", partial(nodes.generate_text_node, router=router))
    g.add_node("generate_image", partial(nodes.generate_image_node, client=client))
    g.add_node("generate_video", partial(nodes.generate_video_node, client=client))
    g.add_node("persist_draft", partial(nodes.persist_draft_node, session_factory=session_factory))
    g.set_entry_point("select_topic")
    g.add_edge("select_topic", "generate_text")
    g.add_edge("generate_text", "generate_image")
    g.add_edge("generate_image", "generate_video")
    g.add_edge("generate_video", "persist_draft")
    g.add_edge("persist_draft", END)
    return g.compile()


async def run(
    *,
    trigger: str = "auto",
    forced_rubric: str | None = None,
    forced_niche: str | None = None,
    client=None,
    router=None,
    session_factory=None,
) -> dict:
    """Прогоняет граф один раз и возвращает финальный state.

    Args:
        trigger: "auto" (ротация) или "manual" (forced_rubric/niche).
        forced_rubric: рубрика для manual-режима.
        forced_niche: ниша для manual-режима.
        client: KieClient (None → создаётся из env).
        router: LLM-роутер (None → дефолтный синглтон).
        session_factory: фабрика синхронной сессии (None → get_session).

    Returns:
        Финальный ContentState как dict (содержит draft_id).
    """
    client = client or _load_kie_client()
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(client=client, router=router, session_factory=session_factory)
    initial: ContentState = {
        "trigger": trigger,
        "forced_rubric": forced_rubric,
        "forced_niche": forced_niche,
        "rubric": "",
        "niche": "",
        "post_text": "",
        "image_path": None,
        "video_path": None,
        "video_status": "skipped",
        "draft_id": None,
        "errors": [],
        "kie_task_ids": {},
    }
    return await compiled.ainvoke(initial)
