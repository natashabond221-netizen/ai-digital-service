"""Детерминированное назначение voice_id персонажам каста.

Жадно проходит труппу: каждому персонажу — следующий свободный голос его группы
пол+возраст; при исчерпании группы циклимся внутри неё (повтор внутри пола лучше
чужого пола). Неизвестная группа → VOICE_FALLBACK. Чистая функция, мутирует cast
in place — вызывается один раз при кастинге, результат персистится в БД.
"""
from __future__ import annotations

from backend.agents.content.factory import media_config as cfg


def _provider_voice_ids(provider: str) -> set[str]:
    """Все допустимые voice_id провайдера (каталог + fallback)."""
    if provider == "openrouter":
        catalog, fallback = cfg.OPENROUTER_VOICE_CAST, cfg.OPENROUTER_VOICE_FALLBACK
    else:
        catalog, fallback = cfg.VOICE_CAST, cfg.VOICE_FALLBACK
    ids = {v for pool in catalog.values() for v in pool}
    ids.add(fallback)
    return ids


def voices_match_provider(cast: list, provider: str) -> bool:
    """True, если все voice_id каста принадлежат каталогу провайдера.

    Ловит рассинхрон «каст с ElevenLabs-именами, а провайдер openrouter»
    (иначе gpt-audio отбивает 400 на невалидном голосе вроде 'Adam').

    Args:
        cast: список персонажей с атрибутом voice_id.
        provider: "kie" | "openrouter".

    Returns:
        True если все голоса валидны для провайдера (пустой voice_id → False).
    """
    valid = _provider_voice_ids(provider)
    return all(h.voice_id and h.voice_id in valid for h in cast)


def assign_voices(cast: list, *, provider: str = "kie") -> None:
    """Назначает hero.voice_id каждому персонажу труппы (in place).

    Args:
        cast: список персонажей с атрибутами gender, age, voice_id.
        provider: "kie" (голоса ElevenLabs) | "openrouter" (голоса OpenAI).
    """
    catalog = cfg.OPENROUTER_VOICE_CAST if provider == "openrouter" else cfg.VOICE_CAST
    fallback = (cfg.OPENROUTER_VOICE_FALLBACK if provider == "openrouter"
                else cfg.VOICE_FALLBACK)
    used_per_group: dict[str, int] = {}
    for hero in cast:
        group = f"{hero.gender}_{hero.age}"
        pool = catalog.get(group)
        if not pool:
            hero.voice_id = fallback
            continue
        i = used_per_group.get(group, 0)
        hero.voice_id = pool[i % len(pool)]
        used_per_group[group] = i + 1
