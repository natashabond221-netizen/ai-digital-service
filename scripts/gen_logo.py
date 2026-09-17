"""Генерация логотипа Studio Digital через KIE (nano-banana).

Зачем отдельный логотип: существующий `frontend/site/assets/logo-a.svg` —
буква «А» для AI Digital Service, агентства по автоматизации. Studio
Digital продаёт другое и другим людям: песню в подарок жене, а не
мультиагентные системы бизнесу. Общий логотип тянул бы не ту ассоциацию.

Что генерируем: знак без текста. Причина — модели пишут кириллицу криво,
а название на сайте уже набрано Playfair Display. Знак и надпись
соберём рядом вручную.

Запуск:
    python scripts/gen_logo.py            # 4 варианта, ~8 ₽
    python scripts/gen_logo.py --one      # один вариант, ~2 ₽
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

import requests
from dotenv import dotenv_values

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
OUT = Path.home() / "Desktop" / "Studio-документы" / "логотип"

MODEL = "google/nano-banana"
CREATE_URL = "https://api.kie.ai/api/v1/jobs/createTask"
INFO_URL = "https://api.kie.ai/api/v1/jobs/recordInfo"

# Общая часть промпта. Держим отдельно: варианты отличаются только идеей
# знака, а требования к форме одинаковы для всех.
BASE = (
    "Minimalist vector logo mark, flat design, centered on solid dark "
    "background #0C0D10. Single accent color: violet #8B5CF6 with subtle "
    "warm gold #E8B78A highlight. Clean geometric shapes, thick confident "
    "strokes, no thin lines. Must stay readable at 32 pixels. "
    "NO TEXT, NO LETTERS, NO WORDS anywhere in the image. "
    "No gradients on the mark itself, no drop shadows, no 3D, no bevel. "
    "Professional brand identity, the kind used by a modern music service."
)

VARIANTS = {
    "note-heart": (
        "A musical note whose round body forms a heart shape. "
        "The heart is unmistakable but geometric, not cute or cartoonish."
    ),
    "wave-gift": (
        "A sound wave — several vertical bars of different heights — where "
        "the bars together form the silhouette of a gift ribbon bow."
    ),
    "play-spark": (
        "A rounded play triangle with a small four-pointed sparkle at its "
        "upper right corner, like a spark of light leaving the button."
    ),
    "two-waves": (
        "Two sound waves curving toward each other and meeting, forming a "
        "shape that reads as both an audio waveform and two people embracing."
    ),
}


def load_key() -> str:
    """Достать ключ KIE из .env.

    Ключ не печатается и не логируется — в выводе только факт наличия.

    Returns:
        Ключ API.

    Raises:
        SystemExit: если ключа нет.
    """
    env = dotenv_values(ROOT / ".env")
    key = env.get("KIE_API_KEY") or env.get("KIEAI_API_KEY") or os.getenv("KIE_API_KEY")
    if not key:
        logger.error("Нет KIE_API_KEY в .env — генерация невозможна")
        raise SystemExit(1)
    return key


def generate(key: str, name: str, idea: str) -> Path | None:
    """Сгенерировать один вариант знака.

    Args:
        key: Ключ KIE.
        name: Короткое имя варианта, станет именем файла.
        idea: Описание идеи знака, подставляется к общему промпту.

    Returns:
        Путь к сохранённому файлу либо None, если не получилось.
    """
    dest = OUT / f"{name}.png"
    if dest.exists():
        logger.info("%-12s уже есть, пропускаю (кредиты не тратятся)", name)
        return dest

    payload = {
        "model": MODEL,
        "input": {"prompt": f"{BASE} {idea}", "image_size": "1:1"},
    }
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    try:
        r = requests.post(CREATE_URL, json=payload, headers=headers, timeout=60)
        r.raise_for_status()
        task_id = r.json().get("data", {}).get("taskId")
    except (requests.RequestException, ValueError) as exc:
        logger.error("%-12s не создалась задача: %s", name, exc)
        return None

    if not task_id:
        logger.error("%-12s KIE не вернул taskId", name)
        return None

    logger.info("%-12s генерируется...", name)

    # Опрос результата. Ограничение по времени, а не бесконечный цикл:
    # зависшая задача не должна держать скрипт.
    for _ in range(60):
        time.sleep(3)
        try:
            info = requests.get(
                INFO_URL, params={"taskId": task_id}, headers=headers, timeout=30
            ).json()
        except (requests.RequestException, ValueError):
            continue

        data = info.get("data", {})
        state = data.get("state")

        if state == "success":
            urls = data.get("resultJson", {})
            if isinstance(urls, str):
                import json

                urls = json.loads(urls)
            links = urls.get("resultUrls") or []
            if not links:
                logger.error("%-12s готово, но ссылок нет", name)
                return None
            try:
                img = requests.get(links[0], timeout=120)
                img.raise_for_status()
                OUT.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(img.content)
                logger.info("%-12s ✅ %s", name, dest.name)
                return dest
            except requests.RequestException as exc:
                logger.error("%-12s не скачалось: %s", name, exc)
                return None

        if state == "fail":
            logger.error("%-12s отклонено: %s", name, data.get("failMsg", "без причины"))
            return None

    logger.error("%-12s не дождались за 3 минуты", name)
    return None


def main() -> int:
    """Сгенерировать варианты логотипа.

    Returns:
        0 при успехе хотя бы одного варианта, 1 если не вышло ничего.
    """
    parser = argparse.ArgumentParser()
    parser.add_argument("--one", action="store_true", help="только первый вариант")
    args = parser.parse_args()

    key = load_key()
    items = list(VARIANTS.items())
    if args.one:
        items = items[:1]

    logger.info("Вариантов: %d, примерно %d ₽\n", len(items), len(items) * 2)

    done = [p for name, idea in items if (p := generate(key, name, idea))]

    if done:
        logger.info("\nГотово: %d из %d", len(done), len(items))
        logger.info("Папка: %s", OUT)
        return 0

    logger.error("\nНи одного варианта не получилось")
    return 1


if __name__ == "__main__":
    sys.exit(main())
