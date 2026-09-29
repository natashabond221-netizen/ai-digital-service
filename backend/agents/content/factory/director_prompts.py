"""Промпт Режиссёра: раскадровка VideoBrief + сборка retry-фидбэка валидатора.

Director system prompt and builders for storyboarding and validation feedback
during iterative brief generation for short-form vertical videos (Reels).
"""
from __future__ import annotations

from backend.agents.content.factory.mode_registry import get_mode
from backend.agents.content.factory.schemas import HeroProfile
from backend.agents.content.factory.script_schemas import Script

DIRECTOR_SYSTEM_PROMPT = (
    "Ты видео-режиссёр коротких вертикальных роликов (Reels). Тему и сюжет "
    "задаёт сценарий, твоё дело — разложить их по кадрам. "
    "Строишь раскадровку из 4-6 сцен по ~2-3 секунды.\n"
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
    "- lines (массив объектов): реплики сцены. Для формата «закадр-нарратив» — "
    "РОВНО ОДНА реплика {\"role\": \"narrator\", \"text\": <фрагмент монолога RU>}: "
    "весь ролик ведёт единый голос-рассказчик ЗАКАДРОМ (не персонажи, не диалог). "
    "Реплика нарратора КОРОТКАЯ — НЕ БОЛЕЕ 9 слов, чтобы уложиться в длину "
    "видеосцены (~5с, темп речи ~2 слова/сек) и голос с субтитром не уехали в "
    "следующую сцену;\n"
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
    "{\"index\": 0, \"visual_desc\": \"владелец за прилавком не успевает отвечать на телефон\", "
    "\"motion\": \"медленный наезд камеры\", \"shot_type\": \"средний\", "
    "\"duration_sec\": 5.0, \"cast_in_scene\": [], "
    "\"lines\": [{\"role\": \"narrator\", \"text\": \"Заявки теряются, пока вы заняты делом\"}], "
    "\"subtitle_ru\": \"Заявки теряются\", "
    "\"sfx\": null, \"continuity_from_prev\": false, \"last_frame_desc\": \"телефон продолжает звонить\"}\n"
    "Верни ТОЛЬКО JSON без пояснений."
)


def build_director_prompt(
    niche: str, topic: str, cast: list[HeroProfile], subtitles_enabled: bool,
    script: Script | None = None, aspect_ratio: str = "9:16",
) -> str:
    """Собирает user-промпт Режиссёра.

    Args:
        niche: ниша.
        topic: тема/рутина ролика.
        cast: труппа (роли доступны Режиссёру для назначения в сцены).
        subtitles_enabled: нужны ли субтитры (влияет на заполнение subtitle_ru).
        script: готовый сценарий от Сценариста (None → Режиссёр выдумывает сам).
        aspect_ratio: ориентация кадра "9:16"|"16:9"|"1:1".

    Returns:
        User-промпт для llm_router.acomplete.
    """
    roster = "; ".join(f"{h.role} ({h.name}): {h.appearance}" for h in cast)
    # Точные значения для cast_in_scene: ТОЛЬКО роль, без имени и скобок. Валидатор
    # сверяет cast_in_scene с этим списком дословно (E2E 2026-07-07: режиссёр копировал
    # "роль (имя)" из ростера → бриф отклонялся).
    roles_list = "; ".join(f'"{h.role}"' for h in cast)
    subs = "Заполни subtitle_ru для реплик." if subtitles_enabled else "Субтитры не нужны."
    orient = {"9:16": "вертикальный", "16:9": "горизонтальный", "1:1": "квадратный"}.get(
        aspect_ratio, "вертикальный")
    # Цель раскадровки — из реестра режимов (формат = данные). Без сценария
    # режим неизвестен: остаётся историческая формулировка про AI-агентов.
    goal = "показывающую, как AI-агент снимает эту рутину бизнеса"
    if script is not None:
        goal = get_mode(script.mode).director_goal
    script_block = ""
    if script is not None:
        beats = "\n".join(
            f"  {b.index}. [{b.purpose}] {b.action}"
            + (f" — реплика: «{b.line}»" if b.line else "")
            + (f" (в кадре: {', '.join(b.who)})" if b.who else "")
            for b in script.beats
        )
        pain_line = f"Боль: {script.pain}\n" if script.pain else ""
        script_block = (
            f"\nГОТОВЫЙ СЦЕНАРИЙ (разложи его беты по кадрам, НЕ выдумывай новый сюжет):\n"
            f"Логлайн: {script.logline}\nТон: {script.tone}\n{pain_line}"
            f"Беты:\n{beats}\nФинальный посыл: {script.message}\n"
            f"Реплики бетов клади в lines сцен ДОСЛОВНО (роль всегда \"narrator\"). "
            f"Держи тон и посыл.\n"
        )
    return (
        f"Ниша: {niche}. Тема ролика: {topic}.\n"
        f"Ориентация кадра: {aspect_ratio} ({orient}).\n"
        f"Труппа (внешность для сцен): {roster}.\n"
        f"В cast_in_scene каждой сцены указывай ТОЛЬКО роли из этого списка, "
        f"дословно, без имени и скобок: {roles_list}.\n"
        f"{subs}\n{script_block}"
        f"Построй раскадровку 4-6 сцен, {goal}. Соблюдай непрерывность сцен. "
        f"Каждая сцена несёт ровно одну реплику рассказчика (role \"narrator\"), "
        f"визуал сцены иллюстрирует смысл её текста."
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
