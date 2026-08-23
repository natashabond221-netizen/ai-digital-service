"""LangGraph-узел генерации текста песни через LLM-роутер фабрики."""
from __future__ import annotations

import re

from loguru import logger

from backend.agents.content.factory.song_meter import (
    METER_TOLERANCE, meter_for, off_meter_lines, scan_lyrics)
from backend.agents.content.factory.song_prompts import build_song_prompt

# Сколько раз просить переписать выбившиеся строки. Один заход мало: проба
# 23.08 на живом Suno — у Claude 5 строк из 8 вне каркаса (до 14 слогов при
# норме 10), и такую строку движок утрамбовывает в музыкальную фразу, сдвигая
# ударения. На слух это и есть жалоба «поёт не с тем ударением»: причина не в
# ударении, а в длине строки. Цикл прерывается сам, как только размер сошёлся
# или очередной переспрос перестал улучшать.
METER_RETRIES = 3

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


def find_off_meter(lyrics: str, genre: str | None) -> list[tuple[str, int]]:
    """Ищет строки, не попавшие ни в размер куплета, ни в размер припева.

    Где чей размер — мы не знаем (текст приходит без разметки, теги ставит
    song_tagger позже), поэтому строка считается битой, только если она не
    подходит НИ под одну из двух целей жанра. Это ловит грубые выбросы и не
    штрафует законный контраст куплет/припев.

    Args:
        lyrics: чистый текст песни.
        genre: жанр — определяет каркас размера.

    Returns:
        Список (строка, число слогов) для выбившихся строк.
    """
    meter = meter_for(genre)
    scanned = scan_lyrics(lyrics)
    bad_verse = set(off_meter_lines(scanned, target=meter.verse_syllables))
    bad_chorus = set(off_meter_lines(scanned, target=meter.chorus_syllables))
    both = bad_verse & bad_chorus
    return [item for item in scanned if item in both]


def build_meter_retry_prompt(
    lyrics: str, genre: str | None, bad: list[tuple[str, int]],
) -> str:
    """Строит промпт переспроса: перепиши только строки, выбившиеся из размера.

    Args:
        lyrics: текст первой попытки.
        genre: жанр (определяет целевые размеры).
        bad: строки-выбросы из find_off_meter.

    Returns:
        Готовый промпт для второго вызова LLM.
    """
    meter = meter_for(genre)
    bad_block = "\n".join(f"- «{line}» — {n} слогов" for line, n in bad)
    return (
        "Вот текст песни, который ты написал. Ритм сбит: перечисленные строки "
        "не попадают в размер, и песня будет спотыкаться при исполнении.\n\n"
        f"Текст:\n{lyrics}\n\n"
        f"Строки не в размере:\n{bad_block}\n\n"
        f"Целевой размер: строка куплета — {meter.verse_syllables} слогов, "
        f"строка припева — {meter.chorus_syllables} слогов "
        f"(допустимо ±{METER_TOLERANCE}). Ударения: {meter.foot}\n"
        "Перепиши ТОЛЬКО эти строки так, чтобы они попали в размер. Смысл, "
        "образы, имена и факты сохрани полностью — меняй лишь формулировку. "
        "Остальные строки оставь дословно как есть. Припев должен повторяться "
        "слово в слово.\n"
        "Верни ТОЛЬКО полный текст песни, без пояснений и без пометок о слогах."
    )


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
    genre = payload.get("genre")
    prompt = build_song_prompt(payload)
    logger.info("song_agent: генерю текст, жанр={}", genre)
    raw = await router.acomplete(
        prompt=prompt, system_prompt="Ты — профессиональный автор песен.",
        task_type="content", raise_on_exhausted=True, max_tokens=4000,
        # Дефолтные 30с роутера рассчитаны на короткие реплики. Полный текст
        # песни (max_tokens=4000) через CF-прокси идёт ~60с — обе модели
        # цепочки рвались по таймауту и отдавали 503 «LLM занят».
        timeout_s=90.0,
    )
    title, lyrics = _split_title(raw or "")

    # Ритм — то, из-за чего текст звучит «суховато». Меряем результат и один
    # раз просим переписать выбившиеся строки. Ровно один переспрос: второй
    # почти не улучшает размер, а стоит ещё ~60с и вызова LLM.
    # Лучший вариант держим отдельно: переспрос может УХУДШИТЬ размер, и
    # тогда отдать надо предыдущий текст, а не последний.
    best_lyrics, best_bad = lyrics, find_off_meter(lyrics, genre)

    for attempt in range(1, METER_RETRIES + 1):
        if not best_bad:
            break
        logger.info("song_agent: {} строк(и) не в размере, переспрос {}/{}",
                    len(best_bad), attempt, METER_RETRIES)
        retry = await router.acomplete(
            prompt=build_meter_retry_prompt(best_lyrics, genre, best_bad),
            system_prompt="Ты — профессиональный автор песен.",
            task_type="content", raise_on_exhausted=True, max_tokens=4000,
            timeout_s=90.0,
        )
        retry_title, retry_lyrics = _split_title(retry or "")
        if not retry_lyrics:
            break
        # Название держим от первой попытки: переспрос про ритм, и модель
        # часто отвечает голым текстом без строки TITLE.
        title = title or retry_title
        retry_bad = find_off_meter(retry_lyrics, genre)
        if len(retry_bad) >= len(best_bad):
            logger.info("song_agent: переспрос {} не улучшил размер "
                        "({} против {}) — останавливаюсь",
                        attempt, len(retry_bad), len(best_bad))
            break
        best_lyrics, best_bad = retry_lyrics, retry_bad

    if best_bad:
        logger.warning("song_agent: {} строк(и) вне размера после {} "
                       "переспросов — отдаю лучшее из полученного",
                       len(best_bad), METER_RETRIES)

    return {"lyrics": best_lyrics, "title": title}
