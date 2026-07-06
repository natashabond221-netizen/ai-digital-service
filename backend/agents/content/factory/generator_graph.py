"""Граф B2a (генератор): load_storyboard → generate_voices → ensure_ref_frames
→ generate_scene_frames → generate_videos → generate_music.

Зависимости через functools.partial (патторн production_graph.py). KIE-клиент —
через _load_kie_client (паттерн content/graph.py). Медиа НЕ монтируется — это
делает B2b; на выходе пути к ассетам в state.
"""
from __future__ import annotations

import os
from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import media_nodes as nodes
from backend.agents.content.factory.media_state import GeneratorState
from backend.db.session import get_session
from backend.services.kie_client import KieClient


def _load_kie_client() -> KieClient:
    """Создаёт KieClient из env (паттерн content/graph.py)."""
    return KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


def _build_graph(*, client, session_factory):
    """Собирает и компилирует граф B2a из 6 узлов.

    Args:
        client: KieClient (медиа-узлы).
        session_factory: фабрика сессии (load_storyboard, ensure_ref_frames).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(GeneratorState)
    g.add_node("load_storyboard", partial(nodes.load_storyboard_node, session_factory=session_factory))
    g.add_node("generate_voices", partial(nodes.generate_voices_node, client=client))
    g.add_node("ensure_ref_frames", partial(nodes.ensure_ref_frames_node, client=client, session_factory=session_factory))
    g.add_node("generate_scene_frames", partial(nodes.generate_scene_frames_node, client=client))
    g.add_node("generate_videos", partial(nodes.generate_videos_node, client=client))
    g.add_node("generate_music", nodes.generate_music_node)  # Suno внутри, без client
    g.set_entry_point("load_storyboard")
    g.add_edge("load_storyboard", "generate_voices")
    g.add_edge("generate_voices", "ensure_ref_frames")
    g.add_edge("ensure_ref_frames", "generate_scene_frames")
    g.add_edge("generate_scene_frames", "generate_videos")
    g.add_edge("generate_videos", "generate_music")
    g.add_edge("generate_music", END)
    return g.compile()


async def run(
    *, niche: str, storyboard_id: str | None = None,
    client=None, session_factory=None,
) -> dict:
    """Прогоняет граф B2a и возвращает финальный state (с ассетами).

    Args:
        niche: ниша.
        storyboard_id: явная раскадровка (None → первая approved ниши).
        client: KieClient (None → из env).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный GeneratorState как dict.
    """
    client = client or _load_kie_client()
    session_factory = session_factory or get_session
    compiled = _build_graph(client=client, session_factory=session_factory)
    initial: GeneratorState = {
        "storyboard_id": storyboard_id, "niche": niche, "topic": "",
        "video_provider": "", "subtitles_enabled": False, "brief": None,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
    }
    return await compiled.ainvoke(initial)
