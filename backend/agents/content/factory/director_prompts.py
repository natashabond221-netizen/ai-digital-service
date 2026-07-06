"""Промпт Режиссёра: раскадровка VideoBrief + сборка retry-фидбэка валидатора.

Director system prompt and builders for storyboarding and validation feedback
during iterative brief generation for short-form vertical videos (Reels).
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import HeroProfile

DIRECTOR_SYSTEM_PROMPT = (
    "Ты видео-режиссёр коротких вертикальных роликов (Reels) о пользе "
    "AI-агентов для бизнеса. Строишь раскадровку из 4-6 сцен по ~2-3 секунды. "
    "Правила непрерывности: если между сценами есть движение или перемещение "
    "(персонаж входит, объект едет), ставь continuity_from_prev=true и опиши "
    "last_frame_desc предыдущей сцены. В каждой сцене укажи cast_in_scene — "
    "роли персонажей в кадре (только из данной труппы). Верни JSON VideoBrief "
    "с ключами world, style_preset, scenes[]."
)


def build_director_prompt(
    niche: str, topic: str, cast: list[HeroProfile], subtitles_enabled: bool,
) -> str:
    """Собирает user-промпт Режиссёра.

    Args:
        niche: ниша.
        topic: тема/рутина ролика.
        cast: труппа (роли доступны Режиссёру для назначения в сцены).
        subtitles_enabled: нужны ли субтитры (влияет на заполнение subtitle_ru).

    Returns:
        User-промпт для llm_router.acomplete.
    """
    roster = "; ".join(f"{h.role} ({h.name}): {h.appearance}" for h in cast)
    subs = "Заполни subtitle_ru для реплик." if subtitles_enabled else "Субтитры не нужны."
    return (
        f"Ниша: {niche}. Тема ролика: {topic}.\n"
        f"Труппа (используй только эти роли в cast_in_scene): {roster}.\n"
        f"{subs}\n"
        f"Построй раскадровку 4-6 сцен, показывающую, как AI-агент снимает эту "
        f"рутину бизнеса. Соблюдай непрерывность сцен."
    )


def build_retry_feedback(errors: list[str]) -> str:
    """Собирает фидбэк для повторной генерации после провала валидации.

    Args:
        errors: список ошибок от validate_brief.

    Returns:
        Текст с перечнем ошибок и инструкцией исправить.
    """
    bullets = "\n".join(f"- {e}" for e in errors)
    return (
        f"Твой прошлый бриф не прошёл проверку. Ошибки:\n{bullets}\n"
        f"Исправь их и верни корректный JSON VideoBrief."
    )
