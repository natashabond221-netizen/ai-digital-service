"""Промпт Режиссёра: раскадровка VideoBrief + сборка retry-фидбэка валидатора.

Director system prompt and builders for storyboarding and validation feedback
during iterative brief generation for short-form vertical videos (Reels).
"""
from __future__ import annotations

from backend.agents.content.factory.schemas import HeroProfile

DIRECTOR_SYSTEM_PROMPT = (
    "Ты видео-режиссёр коротких вертикальных роликов (Reels) о пользе "
    "AI-агентов для бизнеса. Строишь раскадровку из 4-6 сцен по ~2-3 секунды.\n"
    "Верни СТРОГО JSON-объект VideoBrief с ключами:\n"
    "- world (строка): локация, свет, палитра;\n"
    "- style_preset (строка): стиль, например \"cinematic\";\n"
    "- scenes: массив из 4-6 объектов-сцен.\n"
    "Каждая сцена — объект со ВСЕМИ полями:\n"
    "- index (целое, нумерация с 0, по порядку);\n"
    "- visual_desc (строка): что именно в кадре;\n"
    "- motion (строка): движение камеры/объекта;\n"
    "- shot_type (строка): один из \"крупный\" | \"средний\" | \"общий\";\n"
    "- duration_sec (число > 0): длительность сцены в секундах;\n"
    "- cast_in_scene (массив строк): роли персонажей в кадре ДОСЛОВНО из данной "
    "труппы — только роль, без имени и без скобок;\n"
    "- dialogue (строка ИЛИ null): реплика ОДНОГО героя ОДНОЙ строкой на русском "
    "для липсинка. Это ИМЕННО строка, НЕ объект. Если сцена немая — null;\n"
    "- subtitle_ru (строка): русская подпись (\"\" если не нужна);\n"
    "- sfx (строка ИЛИ null): звук/эффект, null если нет;\n"
    "- continuity_from_prev (bool): true, если между сценами есть движение или "
    "перемещение (персонаж входит, объект едет);\n"
    "- last_frame_desc (строка): чем кончается сцена (\"\" если не важно).\n"
    "Реализм и безопасность: показывай сцены как в жизни. Если герой говорит за "
    "рулём — машина стоит или едет спокойно, водитель следит за дорогой и лишь "
    "коротко, естественно взглядывает в сторону, НЕ поворачивается к камере "
    "надолго и не отвлекается от управления.\n"
    "Пример одной валидной сцены:\n"
    "{\"index\": 0, \"visual_desc\": \"мастер у машины смотрит в планшет\", "
    "\"motion\": \"медленный наезд камеры\", \"shot_type\": \"средний\", "
    "\"duration_sec\": 2.5, \"cast_in_scene\": [\"мастер\"], "
    "\"dialogue\": \"Записал вас на десять утра\", \"subtitle_ru\": \"Записал на 10:00\", "
    "\"sfx\": null, \"continuity_from_prev\": false, \"last_frame_desc\": \"мастер берёт планшет\"}\n"
    "Верни ТОЛЬКО JSON без пояснений."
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
    # Точные значения для cast_in_scene: ТОЛЬКО роль, без имени и скобок. Валидатор
    # сверяет cast_in_scene с этим списком дословно (E2E 2026-07-07: режиссёр копировал
    # "роль (имя)" из ростера → бриф отклонялся).
    roles_list = "; ".join(f'"{h.role}"' for h in cast)
    subs = "Заполни subtitle_ru для реплик." if subtitles_enabled else "Субтитры не нужны."
    return (
        f"Ниша: {niche}. Тема ролика: {topic}.\n"
        f"Труппа (внешность для сцен): {roster}.\n"
        f"В cast_in_scene каждой сцены указывай ТОЛЬКО роли из этого списка, "
        f"дословно, без имени и скобок: {roles_list}.\n"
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
