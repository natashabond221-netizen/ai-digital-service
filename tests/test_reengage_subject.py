"""_normalize_subject: всегда ровно один `Re: ` префикс."""
from __future__ import annotations

import pytest

from backend.agents.re_engagement.templates import _normalize_subject


@pytest.mark.parametrize(
    ("inp", "out"),
    [
        ("Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("Re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("RE: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("Re: Re: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("RE:RE: Как оптимизировать учёт?", "Re: Как оптимизировать учёт?"),
        ("re : Тема", "Re: Тема"),
        ("  Re:   Тема   ", "Re: Тема   "),  # ведущие пробелы съели, хвостовые оставили
    ],
)
def test_normalize_subject(inp: str, out: str) -> None:
    assert _normalize_subject(inp) == out


def test_normalize_subject_empty_string() -> None:
    # Пустая тема — теоретически возможно, если outreach_attempts.subject
    # не был записан. Не падаем — отдаём "Re: ".
    assert _normalize_subject("") == "Re: "
