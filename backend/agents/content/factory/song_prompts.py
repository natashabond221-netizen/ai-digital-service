"""Промпт song_agent: данные события → текст песни с тегами усиления.

build_song_prompt — чистая функция, собирает инструкцию для LLM. Требует от
модели вернуть текст с СТРУКТУРНЫМИ тегами Suno ([intro]/[verse]/[chorus]/
[bridge]/[drop]/[outro]) и вплести персональные детали героев из био.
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
        "ОБЯЗАТЕЛЬНО расставь СТРУКТУРНЫЕ теги усиления Suno для мощного трека: "
        "[intro], [verse], [chorus], [bridge], [drop], [outro]. "
        "Верни ТОЛЬКО текст песни с тегами, без пояснений."
    )
