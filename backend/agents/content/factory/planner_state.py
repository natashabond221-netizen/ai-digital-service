"""Состояние графа Планёра контент-фабрики."""
from __future__ import annotations

from typing import TypedDict


class PlannerState(TypedDict):
    """Состояние графа Планёра: раскладывает нишу на рутины-видео.

    Attributes:
        niche: Ниша/тема (например ``"sto"``, ``"legal"``).
        feedback_summary: Краткая сводка удачных тем из content_feedback
            (пустая строка — если истории ещё нет).
        topics: Сгенерированные темы-рутины (список названий видео).
        plan_ids: ID сохранённых записей content_plan в БД.
        errors: Список ошибок при обработке.
    """

    niche: str
    feedback_summary: str
    topics: list[str]
    plan_ids: list[str]
    errors: list[str]
