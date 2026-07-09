"""Детерминированное назначение voice_id персонажам каста.

Жадно проходит труппу: каждому персонажу — следующий свободный голос его группы
пол+возраст; при исчерпании группы циклимся внутри неё (повтор внутри пола лучше
чужого пола). Неизвестная группа → VOICE_FALLBACK. Чистая функция, мутирует cast
in place — вызывается один раз при кастинге, результат персистится в БД.
"""
from __future__ import annotations

from backend.agents.content.factory import media_config as cfg


def assign_voices(cast: list) -> None:
    """Назначает hero.voice_id каждому персонажу труппы (in place).

    Args:
        cast: список персонажей с атрибутами gender, age, voice_id.
    """
    used_per_group: dict[str, int] = {}
    for hero in cast:
        group = f"{hero.gender}_{hero.age}"
        pool = cfg.VOICE_CAST.get(group)
        if not pool:
            hero.voice_id = cfg.VOICE_FALLBACK
            continue
        i = used_per_group.get(group, 0)
        hero.voice_id = pool[i % len(pool)]
        used_per_group[group] = i + 1
