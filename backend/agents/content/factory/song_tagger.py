"""LangGraph-узел теггер: ставит структурные Suno-теги по чистому тексту.

Разграничение с GENRE_STYLES: тембр/стиль трека задаёт media_config.GENRE_STYLES
(параметр style в Suno). Теггер отвечает ТОЛЬКО за структурные теги в теле
текста ([intro]/[verse]/[chorus]/[bridge]/[drop]/[outro]) — аранжировку, не тембр.
"""
from __future__ import annotations

from loguru import logger


def build_tagger_prompt(lyrics: str, genre: str) -> str:
    """Строит промпт для расстановки структурных Suno-тегов.

    Args:
        lyrics: чистый (возможно правленый) текст песни.
        genre: жанр — подсказка, ГДЕ уместны теги (drop для club, bridge для баллады).

    Returns:
        Готовый промпт для LLM.
    """
    return (
        "Вот готовый текст песни. Расставь СТРУКТУРНЫЕ теги Suno для мощного "
        "атмосферного звучания, НЕ меняя слов: [intro], [verse], [chorus], "
        "[bridge], [drop], [outro].\n"
        f"Жанр (подсказка, где уместны акценты): {genre}\n"
        "Не добавляй стилевых описаний голоса/инструментов — только структурные "
        "теги в тексте.\n\n"
        f"Текст:\n{lyrics}\n\n"
        "Верни ТОЛЬКО текст с расставленными тегами, без пояснений."
    )


async def song_tagger_node(lyrics: str, *, genre: str, router) -> dict:
    """Ставит структурные Suno-теги по чистому тексту через LLM-роутер.

    Args:
        lyrics: чистый текст песни.
        genre: жанр (подсказка для расстановки).
        router: LLM-роутер фабрики.

    Returns:
        {"tagged_lyrics": str} — текст со структурными тегами.

    Raises:
        LLMChainExhaustedError: LLM недоступен (ловит вызывающий song_job → фолбэк).
    """
    prompt = build_tagger_prompt(lyrics, genre)
    logger.info("song_tagger: ставлю теги, жанр={}", genre)
    text = await router.acomplete(
        prompt=prompt, system_prompt="Ты — аранжировщик, расставляешь теги Suno.",
        task_type="content", raise_on_exhausted=True,
    )
    return {"tagged_lyrics": (text or "").strip()}
