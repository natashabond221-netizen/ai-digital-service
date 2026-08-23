"""Проба «Claude против DeepSeek»: один промпт, два текста, четыре трека.

Зачем. Замер 23.08 на 3 генерациях показал: по РОВНОСТИ размера deepseek
не хуже Claude (99% строк в каркасе против 95%), а язык у Claude богаче.
На бумаге выбор неочевиден — решать надо на слух, под музыку.

Что делает. Генерит текст обеими моделями на ОДНОМ промпте и поёт оба.
Имя модели уходит в TITLE трека, поэтому в кабинете Suno и в имени файла
сразу видно, где чей вариант — на слух их не перепутать.

Стоимость: 2 песни × 2 трека ≈ 24 кредита (12 кр/трек по замерам выката).
Генерация текста — копейки (Claude ~0.7 ₽, deepseek ~0.04 ₽).

Запуск:
    python scripts/probe_song_models.py --dry   # только тексты, БЕЗ Suno (0 кр)
    python scripts/probe_song_models.py         # платный прогон
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
_env = ROOT / "backend" / ".env"
if not _env.exists():
    _env = ROOT.parents[1] / "backend" / ".env"
load_dotenv(_env)
sys.path.insert(0, str(ROOT))

from backend.agents.content.factory import media_config as cfg  # noqa: E402
from backend.agents.content.factory.media_clients import (  # noqa: E402
    generate_song_suno)
from backend.agents.content.factory.song_meter import (  # noqa: E402
    count_syllables)
from backend.agents.content.factory.song_prompts import (  # noqa: E402
    build_song_prompt)
from backend.core.llm_router import (  # noqa: E402
    OPENROUTER_BASE, OPENROUTER_HEADERS)
from backend.core.settings import settings  # noqa: E402

GENRE = "pop"
SYSTEM = "Ты — профессиональный автор песен."
PAYLOAD = {
    "event": "💜 Что у тебя на душе?", "genre": GENRE,
    "theme": "путешествие на юг к морю на машине", "heroes": [], "guests": [],
    "mood": "весёлое, с иронией",
    "about": ("едем на машине к морю через всю страну, заправки Лукойл и "
              "Газпром, очереди на дизель, цены на бензин, шашлык, Волжск"),
    "special": "смеёмся над ценами, но счастливы в пути", "facts": [],
}


def _strip_title(raw: str) -> str:
    """Убирает служебную строку TITLE и разделитель из ответа LLM.

    Args:
        raw: сырой ответ модели.

    Returns:
        Текст песни без служебных строк.
    """
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if s.startswith("TITLE") or s in ("---", "**---**"):
            continue
        out.append(line)
    return "\n".join(out).strip()


async def lyrics_claude(prompt: str) -> str:
    """Генерит текст нативным Anthropic-эндпоинтом ProxyAPI."""
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(
            f"{settings.anthropic_native_base_url}/messages",
            headers={"Authorization": f"Bearer {settings.openrouter_api_key}",
                     "Content-Type": "application/json",
                     "anthropic-version": "2023-06-01"},
            json={"model": "claude-sonnet-5", "max_tokens": 4000,
                  "system": SYSTEM, "thinking": {"type": "disabled"},
                  "messages": [{"role": "user", "content": prompt}]})
    r.raise_for_status()
    blocks = r.json()["content"]
    return _strip_title(next(b["text"] for b in blocks if b["type"] == "text"))


async def lyrics_deepseek(prompt: str) -> str:
    """Генерит текст через OpenAI-совместимый маршрут (deepseek-chat)."""
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(
            f"{OPENROUTER_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {settings.openrouter_api_key}",
                     "Content-Type": "application/json", **OPENROUTER_HEADERS},
            json={"model": "deepseek/deepseek-chat", "max_tokens": 4000,
                  "temperature": 0.7,
                  "messages": [{"role": "system", "content": SYSTEM},
                               {"role": "user", "content": prompt}]})
    r.raise_for_status()
    return _strip_title(r.json()["choices"][0]["message"]["content"])


async def run(name: str, lyrics: str, *, dry: bool) -> None:
    """Печатает текст с раскладкой слогов и поёт его, если не dry.

    Имя модели идёт в TITLE трека: иначе на слух не понять, где чей вариант.

    Args:
        name: имя модели («CLAUDE» / «DEEPSEEK») — уходит в заголовок трека.
        lyrics: текст песни.
        dry: True — не звать Suno (бесплатно).
    """
    print(f"\n{'=' * 66}\n{name}\n{'=' * 66}")
    for line in lyrics.splitlines():
        s = line.strip()
        print(f"{count_syllables(s):3d}  {s}" if s else "")
    if dry:
        return
    song = await generate_song_suno(
        lyrics=lyrics,
        style=cfg.GENRE_STYLES.get(GENRE, cfg.GENRE_STYLE_FALLBACK),
        title=f"{name} - Дорога к морю",
        callback_url=cfg.SUNO_CALLBACK_URL, model="V5_5",
        max_wait=cfg.SONG_MAX_WAIT, poll_interval=cfg.SONG_POLL,
        vocal_gender="m")
    print(f"\n[{name}] треки (задача {song.task_id}):")
    for t in song.tracks:
        print(f"  {t['url']}")


async def main(dry: bool) -> None:
    """Гонит оба варианта: текст → (опц.) Suno."""
    if not dry:
        print("⚠ ПЛАТНЫЙ прогон Suno (~24 кредита). Ctrl+C для отмены.\n")
    prompt = build_song_prompt(PAYLOAD)
    await run("CLAUDE", await lyrics_claude(prompt), dry=dry)
    await run("DEEPSEEK", await lyrics_deepseek(prompt), dry=dry)
    if not dry:
        print("\nИмя модели — в названии трека: CLAUDE… или DEEPSEEK…")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry", action="store_true", help="без вызова Suno")
    asyncio.run(main(p.parse_args().dry))
