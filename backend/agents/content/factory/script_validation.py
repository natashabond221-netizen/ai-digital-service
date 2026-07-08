"""Детерминированный валидатор Script (инвариант перед дорогой генерацией).

LLM решает ЧТО написать, backend проверяет корректность до передачи Режиссёру.
Ошибки — списком строк для retry-фидбэка (паттерн validate_brief).
"""
from __future__ import annotations

from backend.agents.content.factory.mode_registry import MODES
from backend.agents.content.factory.script_schemas import Script

MIN_BEATS = 3


def validate_script(script: Script) -> list[str]:
    """Проверяет сценарий по правилам режима.

    Args:
        script: сценарий от Сценариста.

    Returns:
        Список человекочитаемых ошибок; пустой = валиден.
    """
    errors: list[str] = []

    mode = MODES.get(script.mode)
    if mode is None:
        errors.append(f"неизвестный режим {script.mode!r}")
        return errors  # без режима остальные правила бессмысленны

    if len(script.beats) < MIN_BEATS:
        errors.append(f"нужно ≥{MIN_BEATS} бит, получено {len(script.beats)}")

    for pos, b in enumerate(script.beats):
        if b.index != pos:
            errors.append(f"index бита должен идти подряд с 0: позиция {pos} → index={b.index}")

    if mode.pain_source in ("icp", "brief") and not (script.pain or "").strip():
        errors.append(f"режим {script.mode}: поле pain (боль) обязательно, пусто")

    if script.mode == "music_clip":
        if script.music_brief is None:
            errors.append("music_clip: music_brief обязателен")
        for pos, b in enumerate(script.beats):
            if b.sung_on_screen and not (b.line or "").strip():
                errors.append(f"бит {pos}: sung_on_screen=True, но line (лирика) пуст")

    return errors
