"""A/B-проба ударений: старый промпт (без метра) против нового (с метром).

Запускает пользователь вручную — это ПЛАТНЫЙ вызов Suno (стоп-точка по
протоколу). Генерит два текста на одних и тех же данных события и поёт оба,
чтобы можно было сравнить на слух, ушли ли неверные ударения.

Стоимость: 2 прогона × 2 трека ≈ 24 кредита (по замерам прод-выката 12 кр/трек).

Запуск:
    python scripts/ab_song_stress.py            # оба варианта, поёт
    python scripts/ab_song_stress.py --dry      # только тексты, БЕЗ Suno (бесплатно)
"""
from __future__ import annotations

import argparse
import asyncio
import re

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory import song_prompts
from backend.agents.content.factory.media_clients import generate_song_suno
from backend.agents.content.factory.song_agent import song_lyrics_node
from backend.agents.content.factory.song_tagger import song_tagger_node
from backend.core.llm_router import router as default_router

# Данные события для пробы. Омографы («замок») и имя с небанальным ударением
# подобраны намеренно — это места, где Suno чаще всего слышно ошибается.
PAYLOAD = {
    "event": "день рождения",
    "genre": "pop",
    "theme": "тёплое поздравление",
    "heroes": [{"name": "Анна", "surname": "", "traits": "добрая и упрямая",
                "habits": "варит плов по выходным", "phrase": "всё будет хорошо",
                "bio": "любит горы и старый замок над рекой"}],
    "guests": [{"name": "Пётр", "role": "друг", "wish": "чтоб мечты сбылись"}],
    "facts": ["познакомились на Алтае", "собака Байкал"],
}

VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"


def syllables(line: str) -> int:
    """Считает слоги в строке (по гласным) — грубая проверка ровности размера.

    Args:
        line: строка текста песни.

    Returns:
        Число гласных в строке.
    """
    return sum(1 for ch in line if ch in VOWELS)


def meter_report(lyrics: str) -> str:
    """Собирает отчёт о слоговом рисунке: строка → число слогов.

    Ровный столбец чисел = ровный размер. Скачки — кандидаты на сбой ударения.

    Args:
        lyrics: текст песни.

    Returns:
        Многострочный отчёт для печати в консоль.
    """
    out = []
    for line in lyrics.splitlines():
        s = line.strip()
        if not s:
            continue
        tag = "     " if re.match(r"^\[.*\]$", s) else f"{syllables(s):>3}  "
        out.append(f"{tag}{s}")
    return "\n".join(out)


async def one_variant(name: str, *, with_meter: bool, dry: bool) -> None:
    """Гонит один вариант: текст → (опц.) теги → (опц.) Suno.

    Args:
        name: подпись варианта для лога.
        with_meter: включать ли в промпт METER_RULES (новое поведение).
        dry: True — не звать Suno (бесплатно, только текст).
    """
    original = song_prompts.METER_RULES
    if not with_meter:
        song_prompts.METER_RULES = ""       # эмулируем старый промпт
    try:
        res = await song_lyrics_node(PAYLOAD, router=default_router)
    finally:
        song_prompts.METER_RULES = original

    lyrics, title = res["lyrics"], res["title"]
    print(f"\n{'=' * 70}\n{name}\n{'=' * 70}")
    print(f"TITLE: {title}\n")
    print(meter_report(lyrics))

    if dry:
        return
    tagged = (await song_tagger_node(
        lyrics, genre=PAYLOAD["genre"], router=default_router))["tagged_lyrics"]
    song = await generate_song_suno(
        lyrics=tagged, style=cfg.GENRE_STYLES.get(PAYLOAD["genre"],
                                                  cfg.GENRE_STYLE_FALLBACK),
        title=title, callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
        max_wait=cfg.SONG_MAX_WAIT, poll_interval=cfg.SONG_POLL)
    print(f"\n[{name}] треки (задача {song.task_id}):")
    for t in song.tracks:
        print(f"  {t['url']} (audioId={t['audio_id']})")


async def main(dry: bool) -> None:
    """Гонит оба варианта последовательно."""
    if not dry:
        print("⚠ ПЛАТНЫЙ прогон Suno (~24 кредита). Ctrl+C для отмены.\n")
    await one_variant("A — СТАРЫЙ промпт (без требований к метру)",
                      with_meter=False, dry=dry)
    await one_variant("B — НОВЫЙ промпт (с METER_RULES)",
                      with_meter=True, dry=dry)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry", action="store_true",
                    help="только тексты, без платного вызова Suno")
    asyncio.run(main(ap.parse_args().dry))
