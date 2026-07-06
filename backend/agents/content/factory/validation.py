"""Детерминированный валидатор storyboard (инвариант GEST).

LLM решает ЧТО снять, backend проверяет, что РАЗРЕШЕНО — невалидный бриф
отклоняется ДО дорогой генерации, не жжёт кредиты. Ошибки — списком строк,
чтобы Режиссёр мог перегенерировать с фидбэком.
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import VideoBrief

MAX_SCENES = 8
MAX_TOTAL_SEC = 60.0
MIN_HERO_APPEARANCE = 20


class StoryboardError(ValueError):
    """Бриф не прошёл валидацию (см. .args[0] — список причин)."""


def validate_brief(brief: VideoBrief) -> list[str]:
    """Проверяет бриф по детерминированным правилам continuity/хронометража.

    Args:
        brief: storyboard-бриф от Режиссёра.

    Returns:
        Список человекочитаемых ошибок; пустой список = бриф валиден.
    """
    errors: list[str] = []
    scenes = brief.scenes

    if not (1 <= len(scenes) <= MAX_SCENES):
        errors.append(f"Ожидалось 1..{MAX_SCENES} сцен, получено {len(scenes)}")

    for pos, sc in enumerate(scenes):
        if sc.index != pos:
            errors.append(f"scene index должен идти подряд с 0: позиция {pos} имеет index={sc.index}")
        if sc.continuity_from_prev and pos == 0:
            errors.append("continuity_from_prev запрещён у первой сцены (стыковаться не с чем)")
        if sc.continuity_from_prev and pos > 0 and not scenes[pos - 1].last_frame_desc.strip():
            errors.append(f"сцена {pos}: continuity_from_prev=True, но у предыдущей пустой last_frame_desc")

    total = sum(sc.duration_sec for sc in scenes)
    if total > MAX_TOTAL_SEC:
        errors.append(f"суммарный хронометраж {total:.1f}s превышает лимит {MAX_TOTAL_SEC:.0f}s")

    if len(brief.hero.appearance.strip()) < MIN_HERO_APPEARANCE:
        errors.append(f"hero.appearance слишком короткий (<{MIN_HERO_APPEARANCE} симв.) — будет рассинхрон героя")

    return errors


def assert_valid_brief(brief: VideoBrief) -> None:
    """Бросает StoryboardError, если бриф невалиден.

    Args:
        brief: storyboard-бриф.

    Raises:
        StoryboardError: если validate_brief вернул непустой список.
    """
    errors = validate_brief(brief)
    if errors:
        raise StoryboardError(errors)
