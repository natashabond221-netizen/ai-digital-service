"""Состояние графа агента-конкурсника."""
from __future__ import annotations

from typing import TypedDict


class ContestState(TypedDict):
    """Состояние прогона: бриф на входе, блок программы на выходе.

    Attributes:
        brief: бриф вечера от ведущего.
        count: сколько конкурсов просить.
        program: готовый блок (dict) или None, если собрать не удалось.
        errors: непрошедшие претензии валидатора — их видит ведущий.
        attempts: сколько попыток ушло (для наблюдаемости).
    """

    brief: dict
    count: int
    program: dict | None
    errors: list[str]
    attempts: int
