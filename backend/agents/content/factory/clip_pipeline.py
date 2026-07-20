"""Конвейер сборки клипа по готовой песне.

Раскадровка строится из текста песни напрямую, без Сценариста: слова уже
написаны, выдумывать три варианта не нужно. Готовый Script уходит в
production_graph.run(script=...).
"""
from __future__ import annotations

import re

from .script_schemas import Beat, Script

_MARKER = re.compile(r"^\s*\[[^\]]*\]\s*$")


def _lyric_lines(lyrics: str) -> list[str]:
    """Отбрасывает служебную разметку Suno и пустые строки."""
    out: list[str] = []
    for raw in lyrics.splitlines():
        line = raw.strip()
        if not line or _MARKER.match(line):
            continue
        out.append(re.sub(r"\[[^\]]*\]", "", line).strip())
    return [x for x in out if x]


def song_to_script(lyrics: str, *, title: str, event: str,
                   scene_sec: int = 6, limit: int | None = None) -> Script:
    """Собирает Script из текста песни: одна строка — один кадр.

    Args:
        lyrics: текст песни, возможно с разметкой Suno.
        title: название песни.
        event: повод (юбилей, свадьба) — задаёт тон.
        scene_sec: длительность одной сцены в секундах.
        limit: ограничение числа сцен для отладочного режима.

    Returns:
        Script с битами по строкам песни.

    Raises:
        ValueError: текст пуст после очистки разметки.
    """
    lines = _lyric_lines(lyrics)
    if not lines:
        raise ValueError("пустой текст песни — нечего раскадровывать")
    if limit is not None:
        lines = lines[:limit]

    beats = [
        Beat(index=i, purpose="verse", action=line, who=["hero"],
             line=line, sung_on_screen=False)
        for i, line in enumerate(lines)
    ]
    return Script(
        mode="music_clip",
        topic=f"{title} — {event}",
        logline=f"Клип-поздравление «{title}» на {event}",
        tone="тёплый, personal, кинематографичный",
        beats=beats,
        message=f"Поздравление с {event}",
        target_duration_sec=float(len(beats) * scene_sec),
        aspect_ratio="9:16",
    )
