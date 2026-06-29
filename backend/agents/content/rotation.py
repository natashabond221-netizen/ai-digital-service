"""Ротация темы контента: детерминированный выбор пары (рубрика, ниша) по шагу.

step берётся из COUNT(*) content_drafts (см. узел select_topic). COUNT
детерминирован и переживает удаления/rejected/параллель лучше, чем
«индекс последней записи +1».
"""
from __future__ import annotations

from backend.agents.content.config import NICHES, RUBRICS


def next_pair(step: int) -> tuple[str, str]:
    """Возвращает (рубрика, ниша) для данного шага ротации.

    Args:
        step: номер шага (например COUNT(*) по content_drafts).

    Returns:
        Пара (rubric, niche). Длины списков (5 и 6) взаимно просты,
        поэтому пары не повторяются 30 шагов.
    """
    return RUBRICS[step % len(RUBRICS)], NICHES[step % len(NICHES)]
