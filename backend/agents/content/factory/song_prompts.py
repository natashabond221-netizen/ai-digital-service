"""Промпт song_agent: данные события → ЧИСТЫЙ текст песни (без Suno-тегов).

build_song_prompt — чистая функция, собирает инструкцию для LLM. Требует
вернуть читаемый текст песни (куплеты/припев словами, без технических меток)
и вплести персональные детали героев из био. Структурные Suno-теги ставит
отдельный song_tagger_node перед генерацией — здесь их НЕ просим.
"""
from __future__ import annotations


def build_song_prompt(payload: dict) -> str:
    """Строит промпт для генерации текста песни.

    Args:
        payload: {event, heroes:[{name,surname,bio}], guests:[{name}],
            theme, genre}.

    Returns:
        Готовый текстовый промпт для LLM.
    """
    heroes = payload.get("heroes") or []
    guests = payload.get("guests") or []
    hero_lines = "\n".join(
        f"- {h.get('name','')} {h.get('surname','')}".strip()
        + (f": {h['bio']}" if h.get("bio") else "")
        for h in heroes
    ) or "- (герои не указаны)"
    guest_names = ", ".join(g.get("name", "") for g in guests) or "(гостей нет)"
    return (
        "Ты — автор песен. Напиши текст песни на русском под событие.\n"
        f"Событие: {payload.get('event','')}\n"
        f"Жанр: {payload.get('genre','')}\n"
        f"Тема/пожелание: {payload.get('theme','')}\n"
        f"Герои (вплети их черты в текст — сделай песню личной):\n{hero_lines}\n"
        f"Гости (можно упомянуть): {guest_names}\n\n"
        "Верни ЧИСТЫЙ читаемый текст песни: куплеты и припев обычными словами, "
        "разделённые пустыми строками. БЕЗ технических меток и структурных тегов. "
        "Только текст песни, без пояснений."
    )
