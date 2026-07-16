"""LangGraph-узел генерации текста песни через LLM-роутер фабрики."""
from __future__ import annotations

from loguru import logger

from backend.agents.content.factory.song_prompts import build_song_prompt


async def song_lyrics_node(payload: dict, *, router) -> dict:
    """Генерит ЧИСТЫЙ текст песни (без Suno-тегов) из данных события.

    Args:
        payload: {event, heroes, guests, theme, genre}.
        router: LLM-роутер фабрики (как в generate_text_node).

    Returns:
        {"lyrics": str} — чистый текст песни (теги ставит song_tagger_node).

    Raises:
        LLMChainExhaustedError: LLM недоступен (пробрасывается наверх).
    """
    prompt = build_song_prompt(payload)
    logger.info("song_agent: генерю текст, жанр={}", payload.get("genre"))
    text = await router.acomplete(
        prompt=prompt, system_prompt="Ты — профессиональный автор песен.",
        task_type="content", raise_on_exhausted=True,
    )
    return {"lyrics": (text or "").strip()}
