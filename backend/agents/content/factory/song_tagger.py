"""LangGraph-узел теггер: ставит структурные Suno-теги по чистому тексту.

Разграничение с GENRE_STYLES: тембр/стиль трека задаёт media_config.GENRE_STYLES
(параметр style в Suno). Теггер отвечает ТОЛЬКО за структурные теги в теле
текста ([intro]/[verse]/[chorus]/[bridge]/[drop]/[outro]) — аранжировку, не тембр.
Исключение — «Праздник» (ручка Studio): звуки зала и подпевка гостей живут
только в теле текста, стилем их не передать (проба 02.10.2026).
"""
from __future__ import annotations

import re

from loguru import logger


class TaggerChangedWordsError(ValueError):
    """LLM поменял, выкинул или переставил слова песни."""


# Выверено пробой 02.10.2026: зал в интро и подпевка слышны, аплодисменты
# в аутро еле слышны (оставлены — не вредят, но на фронте не обещаются).
_FESTIVE_SOME = (
    "Добавь праздник: перед последним припевом отдельной строкой "
    "[Break: hand claps]. В припеве у 1–2 строк добавь в конце бэк-эхо в "
    "круглых скобках — гости подпевают, например «Галя, с днём рождения "
    "(Галя!)». В круглых скобках — ТОЛЬКО слова, которые уже стоят в этой "
    "же строке (имя, последнее слово): скобки поются вслух.\n"
)
_FESTIVE_FULL = _FESTIVE_SOME + (
    "Ещё: первой строкой [Intro: glasses clinking, crowd chatter]; последний "
    "припев начни тегом [Final Chorus: key change, crowd singing along]; "
    "после него [Outro: applause and cheering] и последней строкой [End].\n"
)
_FESTIVE_PROMPTS = {"some": _FESTIVE_SOME, "full": _FESTIVE_FULL}


def build_tagger_prompt(lyrics: str, genre: str, festive: str = "none") -> str:
    """Строит промпт для расстановки структурных Suno-тегов.

    Args:
        lyrics: чистый (возможно правленый) текст песни.
        genre: жанр — подсказка, ГДЕ уместны теги (drop для club, bridge для баллады).
        festive: «Праздник» — none | some | full (звуки зала, хлопки, подпевка).

    Returns:
        Готовый промпт для LLM.
    """
    return (
        "Вот готовый текст песни. Расставь СТРУКТУРНЫЕ теги Suno для мощного "
        "атмосферного звучания, НЕ меняя слов: [intro], [verse], [chorus], "
        "[bridge], [drop], [outro].\n"
        f"Жанр (подсказка, где уместны акценты): {genre}\n"
        "Не добавляй стилевых описаний голоса/инструментов — только структурные "
        "теги в тексте.\n"
        f"{_FESTIVE_PROMPTS.get(festive, '')}\n"
        f"Текст:\n{lyrics}\n\n"
        "Верни ТОЛЬКО текст с расставленными тегами, без пояснений."
    )


_TAG = re.compile(r"\[[^\]]*\]")
_PARENS = re.compile(r"\([^)]*\)")
_ECHO = re.compile(r"\s*\([^)]*\)")    # скобка вместе с пробелом перед ней


def _words(text: str) -> list[str]:
    """Слова текста без регистра и различия е/ё."""
    return re.findall(r"\w+", text.lower().replace("ё", "е"))


def check_tagged(original: str, tagged: str) -> str:
    """Проверяет ответ тегера: слова песни целы, бэк-эхо не выдумано.

    Suno поёт всё, что не в квадратных скобках, — и круглые скобки тоже.
    Поэтому скобка с новым словом убирается, а изменённый текст песни
    не принимается вовсе.

    Args:
        original: текст, отданный тегеру.
        tagged: ответ LLM.

    Returns:
        tagged без выдуманных бэк-эхо.

    Raises:
        TaggerChangedWordsError: слова исходного текста изменены, пропущены
            или переставлены.
    """
    own = set(_PARENS.findall(original))      # скобки автора не трогаем
    lines = []
    for line in tagged.splitlines():
        if not _PARENS.search(line):
            lines.append(line)
            continue
        allowed = set(_words(_PARENS.sub(" ", _TAG.sub(" ", line))))

        def _echo(m: re.Match) -> str:
            group = m.group(0).strip()
            ok = group in own or set(_words(group)) <= allowed
            return m.group(0) if ok else ""
        lines.append(_ECHO.sub(_echo, line).rstrip())
    cleaned = "\n".join(lines)

    def _song(text: str) -> list[str]:
        return _words(_PARENS.sub(" ", _TAG.sub(" ", text)))
    if _song(cleaned) != _song(original):
        raise TaggerChangedWordsError("тегер изменил слова песни")
    return cleaned


async def song_tagger_node(lyrics: str, *, genre: str, router,
                           festive: str = "none") -> dict:
    """Ставит структурные Suno-теги по чистому тексту через LLM-роутер.

    Args:
        lyrics: чистый текст песни.
        genre: жанр (подсказка для расстановки).
        router: LLM-роутер фабрики.
        festive: «Праздник» — none | some | full.

    Returns:
        {"tagged_lyrics": str} — текст со структурными тегами.

    Raises:
        LLMChainExhaustedError: LLM недоступен (ловит вызывающий song_job → фолбэк).
        TaggerChangedWordsError: LLM испортил слова (song_job → фолбэк).
    """
    prompt = build_tagger_prompt(lyrics, genre, festive)
    logger.info("song_tagger: ставлю теги, жанр={}, праздник={}", genre, festive)
    text = await router.acomplete(
        prompt=prompt, system_prompt="Ты — аранжировщик, расставляешь теги Suno.",
        task_type="content", raise_on_exhausted=True,
    )
    return {"tagged_lyrics": check_tagged(lyrics, (text or "").strip())}
