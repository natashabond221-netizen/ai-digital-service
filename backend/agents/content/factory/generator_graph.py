"""Граф B2a (генератор): load_storyboard → generate_voices → audio_qa →
ensure_ref_frames → generate_scene_frames → generate_videos → generate_music.

Зависимости через functools.partial (патторн production_graph.py). KIE-клиент —
через _load_kie_client (паттерн content/graph.py). Медиа НЕ монтируется — это
делает B2b; на выходе пути к ассетам в state.
"""
from __future__ import annotations

import os
from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import assembly_nodes as bnodes
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import media_nodes as nodes
from backend.agents.content.factory.media_state import GeneratorState
from backend.db.session import get_session
from backend.services.kie_client import KieClient


def _load_kie_client() -> KieClient:
    """Создаёт KieClient из env (паттерн content/graph.py)."""
    return KieClient(base_url=cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


def _build_graph(*, client, session_factory):
    """Собирает и компилирует граф B2a из 7 узлов.

    Args:
        client: KieClient (медиа-узлы).
        session_factory: фабрика сессии (load_storyboard, ensure_ref_frames).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(GeneratorState)
    g.add_node("load_storyboard", partial(nodes.load_storyboard_node, session_factory=session_factory))
    g.add_node("generate_voices", partial(nodes.generate_voices_node, client=client))
    g.add_node("audio_qa", partial(nodes.audio_qa_node, judge=nodes.audio_qa.judge_voice))
    g.add_node("ensure_ref_frames", partial(nodes.ensure_ref_frames_node, client=client, session_factory=session_factory))
    g.add_node("generate_scene_frames", partial(nodes.generate_scene_frames_node, client=client))
    g.add_node("generate_videos", partial(nodes.generate_videos_node, client=client))
    g.add_node("qa_scene", partial(nodes.qa_scene_node,
                                   judge=nodes.qa_judge.judge_scene,
                                   extract=nodes.qa_judge.extract_frames))
    g.add_node("generate_music", nodes.generate_music_node)  # Suno внутри, без client
    g.set_entry_point("load_storyboard")
    g.add_edge("load_storyboard", "generate_voices")
    g.add_edge("generate_voices", "audio_qa")
    g.add_conditional_edges("audio_qa", nodes._route_after_audio_qa,
                            {"generate_voices": "generate_voices",
                             "ensure_ref_frames": "ensure_ref_frames"})
    g.add_edge("ensure_ref_frames", "generate_scene_frames")
    g.add_edge("generate_scene_frames", "generate_videos")
    g.add_edge("generate_videos", "qa_scene")
    g.add_conditional_edges("qa_scene", nodes._route_after_qa,
                            {"generate_videos": "generate_videos",
                             "generate_music": "generate_music"})
    g.add_edge("generate_music", END)
    return g.compile()


async def run(
    *, niche: str, storyboard_id: str | None = None, aspect_ratio: str = "9:16",
    mode: str = "sales_reels", client=None, session_factory=None,
) -> dict:
    """Прогоняет граф B2a и возвращает финальный state (с ассетами).

    Args:
        niche: ниша.
        storyboard_id: явная раскадровка (None → первая approved ниши).
        aspect_ratio: ориентация кадра "9:16"|"16:9"|"1:1".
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
        "video_provider": "", "subtitles_enabled": False, "aspect_ratio": aspect_ratio,
        # флаги провайдера перетрёт load_storyboard_node данными storyboard
        "image_provider": "kie", "video_provider_platform": "kie",
        "audio_provider": "kie", "video_model": "wan-2.6",
        "mode": mode, "brief": None,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": cfg.QA_RETRY_BUDGET,
        "retry_indices": [], "scene_attempts": {},
        "audio_scores": [], "audio_qa_budget": cfg.AUDIO_QA_RETRY_BUDGET,
        "audio_retry_indices": [], "audio_scene_attempts": {},
    }
    return await compiled.ainvoke(initial)


def _build_full_graph(*, client, session_factory):
    """Собирает полный граф B2 (B2a-генератор + B2b-монтаж).

    Args:
        client: KieClient.
        session_factory: фабрика сессии.

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(GeneratorState)
    # B2a
    g.add_node("load_storyboard", partial(nodes.load_storyboard_node, session_factory=session_factory))
    g.add_node("generate_voices", partial(nodes.generate_voices_node, client=client))
    g.add_node("audio_qa", partial(nodes.audio_qa_node, judge=nodes.audio_qa.judge_voice))
    g.add_node("ensure_ref_frames", partial(nodes.ensure_ref_frames_node, client=client, session_factory=session_factory))
    g.add_node("generate_scene_frames", partial(nodes.generate_scene_frames_node, client=client))
    g.add_node("generate_videos", partial(nodes.generate_videos_node, client=client))
    g.add_node("qa_scene", partial(nodes.qa_scene_node,
                                   judge=nodes.qa_judge.judge_scene,
                                   extract=nodes.qa_judge.extract_frames))
    g.add_node("generate_music", nodes.generate_music_node)
    # B2b — assemble/qa через partial с ЯВНЫМИ run/probe/probe_yavg (ссылка на
    # модульные функции). Голый bnodes.assemble_node связал бы дефолт run=_run в
    # __kwdefaults__ при импорте, и monkeypatch(an._run) в тестах не подхватился
    # бы; partial(..., run=bnodes._run) резолвит имя при построении графа (внутри
    # run_full, уже ПОСЛЕ monkeypatch теста) — мок подхватывается.
    g.add_node("assemble", partial(bnodes.assemble_node, run=bnodes._run, probe=bnodes._probe_duration))
    g.add_node("qa_brightness", partial(bnodes.qa_brightness_node, probe_yavg=bnodes._probe_yavg))
    g.add_node("persist_prompts", partial(bnodes.persist_prompts_node, session_factory=session_factory))
    g.add_node("persist_draft", partial(bnodes.persist_draft_node, session_factory=session_factory))
    g.set_entry_point("load_storyboard")
    g.add_edge("load_storyboard", "generate_voices")
    g.add_edge("generate_voices", "audio_qa")
    g.add_conditional_edges("audio_qa", nodes._route_after_audio_qa,
                            {"generate_voices": "generate_voices",
                             "ensure_ref_frames": "ensure_ref_frames"})
    g.add_edge("ensure_ref_frames", "generate_scene_frames")
    g.add_edge("generate_scene_frames", "generate_videos")
    g.add_edge("generate_videos", "qa_scene")
    g.add_conditional_edges("qa_scene", nodes._route_after_qa,
                            {"generate_videos": "generate_videos",
                             "generate_music": "generate_music"})
    g.add_edge("generate_music", "assemble")
    g.add_edge("assemble", "qa_brightness")
    g.add_edge("qa_brightness", "persist_prompts")
    g.add_edge("persist_prompts", "persist_draft")
    g.add_edge("persist_draft", END)
    return g.compile()


async def run_full(
    *, niche: str, storyboard_id: str | None = None, aspect_ratio: str = "9:16",
    mode: str = "sales_reels", client=None, session_factory=None,
) -> dict:
    """Прогоняет полный граф B2 (генерация + монтаж) до черновика.

    Args:
        niche: ниша.
        storyboard_id: явная раскадровка (None → первая approved).
        aspect_ratio: ориентация кадра "9:16"|"16:9"|"1:1".
        client: KieClient (None → из env).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный GeneratorState как dict (final_video_path, draft_id).
    """
    client = client or _load_kie_client()
    session_factory = session_factory or get_session
    compiled = _build_full_graph(client=client, session_factory=session_factory)
    initial: GeneratorState = {
        "storyboard_id": storyboard_id, "niche": niche, "topic": "",
        "video_provider": "", "subtitles_enabled": False, "aspect_ratio": aspect_ratio,
        # флаги провайдера перетрёт load_storyboard_node данными storyboard
        "image_provider": "kie", "video_provider_platform": "kie",
        "audio_provider": "kie", "video_model": "wan-2.6",
        "mode": mode, "brief": None,
        "scene_prompts": [], "scene_voices": [], "ref_frames": {},
        "scene_frames": [], "scene_videos": [], "music_path": None,
        "final_video_path": None, "draft_id": None, "errors": [],
        "scene_scores": [], "qa_retry_budget": cfg.QA_RETRY_BUDGET,
        "retry_indices": [], "scene_attempts": {},
        "audio_scores": [], "audio_qa_budget": cfg.AUDIO_QA_RETRY_BUDGET,
        "audio_retry_indices": [], "audio_scene_attempts": {},
    }
    return await compiled.ainvoke(initial)
