"""LangGraph-узел генерации текста песни через LLM-роутер фабрики."""
from __future__ import annotations

import re

from loguru import logger

from backend.agents.content.factory.song_prompts import build_song_prompt

_STRUCTURAL = re.compile(
    r"^\s*(\[.*\]|куплет|припев|verse|chorus|intro|outro|bridge)", re.I)


def fallback_title(lyrics: str) -> str:
    """Название из первой содержательной строки текста (≤60 симв.).

    Пропускает пустые строки и структурные метки ([Verse], «Куплет 1» и т.п.).

    Args:
        lyrics: текст песни (чистый или с тегами).

    Returns:
        Первая содержательная строка (обрезана до 60 симв.) или "".
    """
    for line in (lyrics or "").splitlines():
        s = line.strip().rstrip(":")
        if s and not _STRUCTURAL.match(s):
            return s[:60]
    return ""


def _split_title(raw: str) -> tuple[str, str]:
    """Разбирает ответ LLM 'TITLE: ...\\n---\\n<текст>' → (title, lyrics).

    Args:
        raw: сырой ответ LLM.

    Returns:
        Кортеж (title, lyrics); title ≤60 симв., фолбэк по первой строке.
    """
    text = (raw or "").strip()
    title = ""
    # Разметка вокруг заголовка снимается ДО проверки: LLM возвращает и
    # «TITLE: ...», и «**TITLE: ...**» (прод 2026-08-13, «Агатовые сны»).
    # Без этого условие не срабатывало, и метка оставалась И в названии,
    # И первой строкой текста — дальше она уезжала в титры клипа.
    if re.match(r"^[*_#>\s]*title\s*[:：]", text, re.IGNORECASE):
        head, _, rest = text.partition("---")
        title = head.split(":", 1)[1].strip().strip("*_#> \t")[:60]
        text = rest.strip()
    if not title:
        title = fallback_title(text)
    return title, text


async def song_lyrics_node(payload: dict, *, router) -> dict:
    """Генерит ЧИСТЫЙ текст песни (без Suno-тегов) + название из данных события.

    Args:
        payload: {event, heroes, guests, theme, genre, mood, about, special}.
        router: LLM-роутер фабрики (как в generate_text_node).

    Returns:
        {"lyrics": str, "title": str} — чистый текст (теги ставит
        song_tagger_node) и короткое название (LLM или фолбэк).

    Raises:
        LLMChainExhaustedError: LLM недоступен (пробрасывается наверх).
    """
    prompt = build_song_prompt(payload)
    logger.info("song_agent: генерю текст, жанр={}", payload.get("genre"))
    raw = await router.acomplete(
        prompt=prompt, system_prompt="Ты — профессиональный автор песен.",
        task_type="content", raise_on_exhausted=True, max_tokens=4000,
        # Дефолтные 30с роутера рассчитаны на короткие реплики. Полный текст
        # песни (max_tokens=4000) через CF-прокси идёт ~60с — обе модели
        # цепочки рвались по таймауту и отдавали 503 «LLM занят».
        timeout_s=90.0,
    )
    title, lyrics = _split_title(raw or "")
    return {"lyrics": lyrics, "title": title}
