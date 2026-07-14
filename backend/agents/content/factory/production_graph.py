"""Граф B1 (мозг линии): load_topic → ensure_cast → direct_storyboard → engineer_prompts.

Зависимости через functools.partial (паттерн planner_graph.py). Медиа НЕ
генерится — на выходе валидированный бриф + provider-промпты (это делает B2).
"""
from __future__ import annotations

from functools import partial

from langgraph.graph import END, StateGraph

from backend.agents.content.factory import production_nodes as nodes
from backend.agents.content.factory.production_state import ProductionState
from backend.core.llm_router import router as default_router
from backend.db.session import get_session


def _build_graph(*, router, session_factory):
    """Собирает и компилирует граф B1 из 4 узлов.

    Args:
        router: LLM-роутер (ensure_cast, direct_storyboard).
        session_factory: фабрика сессии (load_topic, ensure_cast, engineer_prompts).

    Returns:
        Скомпилированный граф.
    """
    g = StateGraph(ProductionState)
    g.add_node("load_topic", partial(nodes.load_topic_node, session_factory=session_factory))
    g.add_node("ensure_cast", partial(nodes.ensure_cast_node, router=router, session_factory=session_factory))
    g.add_node("direct_storyboard", partial(nodes.direct_storyboard_node, router=router))
    g.add_node("engineer_prompts", partial(nodes.engineer_prompts_node, session_factory=session_factory))
    g.add_node("persist_storyboard", partial(nodes.persist_storyboard_node, session_factory=session_factory))
    g.set_entry_point("load_topic")
    g.add_edge("load_topic", "ensure_cast")
    g.add_edge("ensure_cast", "direct_storyboard")
    g.add_edge("direct_storyboard", "engineer_prompts")
    g.add_edge("engineer_prompts", "persist_storyboard")
    g.add_edge("persist_storyboard", END)
    return g.compile()


async def run(
    *, niche: str, provider: str = "grok", forced_topic: str | None = None,
    subtitles_enabled: bool = False, script=None, aspect_ratio: str = "9:16",
    image_provider: str = "kie", video_provider_platform: str = "kie",
    audio_provider: str = "kie", video_model: str = "wan-2.6",
    router=None, session_factory=None,
) -> dict:
    """Прогоняет граф B1 и возвращает финальный state (со scene_prompts).

    Args:
        niche: ниша.
        provider: целевой провайдер промптов (grok | kling | nano-banana).
        forced_topic: ручная тема (None → берётся из content_plan).
        subtitles_enabled: нужны ли субтитры.
        script: готовый сценарий от Сценариста (None → Режиссёр выдумывает сам).
        aspect_ratio: ориентация кадра "9:16"|"16:9"|"1:1".
        image_provider: провайдер кадров (kie | openrouter).
        video_provider_platform: платформа видео-сцен (kie | openrouter).
        audio_provider: провайдер озвучки (kie | openrouter).
        video_model: модель видео (wan-2.6 | seedance-1-5-pro | ...).
        router: LLM-роутер (None → дефолтный).
        session_factory: фабрика сессии (None → get_session).

    Returns:
        Финальный ProductionState как dict.
    """
    router = router or default_router
    session_factory = session_factory or get_session
    compiled = _build_graph(router=router, session_factory=session_factory)
    initial: ProductionState = {
        "niche": niche, "topic": "", "provider": provider,
        "forced_topic": forced_topic, "plan_id": None,
        "subtitles_enabled": subtitles_enabled, "cast": [], "brief": None,
        "scene_prompts": [], "validation_attempts": 0, "errors": [],
        "storyboard_id": None, "script": script, "aspect_ratio": aspect_ratio,
        "image_provider": image_provider,
        "video_provider_platform": video_provider_platform,
        "audio_provider": audio_provider, "video_model": video_model,
    }
    return await compiled.ainvoke(initial)
