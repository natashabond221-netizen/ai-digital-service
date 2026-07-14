"""Состояние графа B1 (мозг производственной линии).

Determines the full state structure for the content factory production graph,
including input parameters, intermediate artifacts, and validation tracking.
"""
from __future__ import annotations

from typing import TypedDict

from backend.agents.content.factory.schemas import HeroProfile, VideoBrief
from backend.agents.content.factory.script_schemas import Script


class ProductionState(TypedDict):
    """Complete state for content factory B1 production graph.

    Attributes:
        niche: Business niche/category (e.g., "sto", "wholesale").
        topic: Specific routine or theme for the video.
        provider: Video generation provider (grok | kling | nano-banana).
        forced_topic: Override topic if specified; None for automatic routing.
        plan_id: Reference to plan document if present; None otherwise.
        subtitles_enabled: Whether to generate Russian subtitles.
        cast: Assembled cast of 2-4 heroes with profiles.
        brief: Generated VideoBrief with storyboard; None before generation.
        scene_prompts: List of per-scene prompt dictionaries for executor.
        validation_attempts: Count of validation retry cycles.
        errors: List of validation error messages from last attempt.
        storyboard_id: Persisted storyboard id; None before persist_storyboard.
        script: Готовый сценарий от Сценариста (None → Режиссёр выдумывает сам).
        aspect_ratio: Ориентация кадра "9:16"|"16:9"|"1:1".
        image_provider: Провайдер кадров (kie | openrouter).
        video_provider_platform: Платформа видео-сцен (kie | openrouter).
        audio_provider: Провайдер озвучки (kie | openrouter).
        video_model: Модель видео (wan-2.6 | seedance-1-5-pro | ...).
    """

    niche: str
    topic: str
    provider: str
    forced_topic: str | None
    plan_id: str | None
    subtitles_enabled: bool
    cast: list[HeroProfile]
    brief: VideoBrief | None
    scene_prompts: list[dict]
    validation_attempts: int
    errors: list[str]
    storyboard_id: str | None
    script: Script | None
    aspect_ratio: str
    image_provider: str
    video_provider_platform: str
    audio_provider: str
    video_model: str
