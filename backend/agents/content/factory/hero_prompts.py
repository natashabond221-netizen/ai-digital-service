"""Промпт генерации каста ниши (труппа 2-4 персонажа с ролями).

Cast generation system prompt and builder for assembling a niche-specific
cast of 2-4 characters with names, roles, appearance descriptions, and voice traits.
"""
from __future__ import annotations

CAST_SYSTEM_PROMPT = (
    "Ты кастинг-директор для короткого видео о бизнесе. Придумай труппу "
    "персонажей для ниши: живых, узнаваемых людей с профессиональными ролями. "
    "У каждого — имя, роль, толстое описание внешности (50-80 слов: возраст, "
    "телосложение, одежда, черты лица) и тембр голоса. Верни JSON-массив "
    "объектов с ключами name, role, appearance, voice_desc, gender, age. "
    "gender — строго \"male\" или \"female\". age — строго \"young\" (до ~30), "
    "\"adult\" (30-60) или \"child\" (ребёнок). Пол и возраст должны "
    "соответствовать внешности персонажа."
)


def build_cast_prompt(niche: str) -> str:
    """Собирает user-промпт для генерации каста ниши.

    Args:
        niche: ниша (например ``"sto"``).

    Returns:
        User-промпт для llm_router.acomplete.
    """
    return (
        f"Ниша: {niche}.\n"
        f"Создай труппу из 2-4 персонажей, которые естественно появляются в "
        f"роликах этой ниши (например: мастер, приёмщик, клиент). Каждый — с "
        f"уникальной внешностью для консистентности между роликами."
    )
