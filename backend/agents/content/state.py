# backend/agents/content/state.py
"""Состояние графа агента-контентщика."""
from __future__ import annotations

from typing import TypedDict


class ContentState(TypedDict):
    # вход
    trigger: str               # "auto" | "manual"
    forced_rubric: str | None
    forced_niche: str | None
    # выбрано ротацией
    rubric: str
    niche: str
    # сгенерировано
    post_text: str
    image_path: str | None
    video_path: str | None
    video_status: str          # "ok" | "failed" | "skipped"
    # результат
    draft_id: str | None
    errors: list[str]
    kie_task_ids: dict[str, str]
