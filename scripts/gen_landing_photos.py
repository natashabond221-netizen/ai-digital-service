"""Генерация фотографий для лендинга Studio Digital через KIE (nano-banana).

Кадры безличные: конкретных людей не повторяем, лица никого не изображают.
Стиль задан дизайн-системой — docs/design/landing-design-system.md §9:
тёплый естественный свет, живая эмоция, без стоковой пластмассы.

Запуск:
    python scripts/gen_landing_photos.py --probe        # 1 кадр, ~4 кредита
    python scripts/gen_landing_photos.py                # все, ~44 кредита
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

import httpx
from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.services.kie_client import KieClient, KieError  # noqa: E402

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("gen_landing_photos")

KIE_BASE_URL = "https://api.kie.ai"
MODEL = "google/nano-banana"
DEST_DIR = Path("frontend/landing/assets/photos")
MAX_WAIT = 180
POLL = 5

# Общий хвост промпта: держит единый визуальный язык всех кадров.
STYLE = (
    "documentary photography, natural warm window light, golden hour, "
    "candid unposed moment, genuine emotion, shallow depth of field, "
    "35mm film look, soft grain, muted warm color grade, "
    "no text, no watermark, no logo"
)

# (имя файла, пропорции, суть кадра)
SHOTS: list[tuple[str, str, str]] = [
    # — Поводы —
    ("wedding", "3:4",
     "a bride and groom laughing together outdoors after the ceremony, "
     "confetti in the air, soft evening sun behind them"),
    ("anniversary", "3:4",
     "a couple in their fifties dancing slowly in a warmly lit living room, "
     "family photographs on the wall behind them"),
    ("birthday", "3:4",
     "a child blowing out candles on a birthday cake, "
     "family faces lit by the candle glow, cozy home interior"),
    ("family", "3:4",
     "three generations of a family sitting close together on a sofa, "
     "looking at a phone screen, warm lamp light"),
    # — Как это работает —
    ("step-photos", "1:1",
     "hands spreading printed photographs across a wooden table, "
     "warm afternoon light from a window"),
    ("step-listen", "1:1",
     "a young woman with headphones, eyes closed, smiling while listening, "
     "soft window light on her face"),
    ("step-gift", "1:1",
     "two people watching something on a phone together and reacting with joy, "
     "warm interior, phone screen glow on their faces"),
    # — Атмосферные —
    # Переформулирован 14.09: исходная версия ("close-up of hands holding a
    # phone") отбивалась фильтром Google. Кадр от третьего лица проходит.
    ("hands-phone", "3:4",
     "a woman sitting by a window in the evening, holding a smartphone and "
     "smiling at the screen, warm city lights blurred behind her"),
    ("toast", "16:9",
     "a small group raising glasses at a celebration table, "
     "string lights overhead, warm evening atmosphere"),
    ("hug", "3:4",
     "an adult daughter hugging her mother, both smiling, "
     "soft daylight from a window"),
    ("friends", "16:9",
     "a group of friends laughing around a table at a home party, "
     "warm lamps, genuine candid moment"),
    # — Портреты для демо-клипа (герои Аня и Максим) —
    # Studio просит отдельное фото на каждого героя, а групповые кадры
    # после обрезки лица не дотягивают до MIN_SIDE=256.
    ("hero-anya", "3:4",
     "portrait of a woman in her late twenties with long light brown hair, "
     "warm smile, looking at the camera, soft natural window light, "
     "simple neutral background"),
    ("hero-maxim", "3:4",
     "portrait of a man in his early thirties with short dark hair and "
     "light stubble, warm friendly smile, looking at the camera, "
     "soft natural window light, simple neutral background"),
]


async def _download(client: httpx.AsyncClient, url: str, dest: Path) -> None:
    """Скачивает готовый файл по URL в dest.

    Args:
        client: открытый httpx-клиент.
        url: адрес готового изображения.
        dest: куда сохранить.

    Raises:
        httpx.HTTPError: сетевой сбой или не-2xx ответ.
    """
    resp = await client.get(url, timeout=60)
    resp.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(resp.content)


async def generate(shots: list[tuple[str, str, str]]) -> tuple[int, int]:
    """Генерирует кадры и складывает их в DEST_DIR.

    Args:
        shots: список (имя, пропорции, суть кадра).

    Returns:
        Кортеж (сколько получилось, сколько не получилось).
    """
    api_key = os.getenv("KIE_API_KEY")
    if not api_key:
        log.error("KIE_API_KEY не найден в окружении")
        return 0, len(shots)

    kie = KieClient(base_url=KIE_BASE_URL, api_key=api_key)
    ok = failed = 0

    async with httpx.AsyncClient() as http:
        for name, ratio, subject in shots:
            dest = DEST_DIR / f"{name}.png"
            # Готовый кадр ищем и в PNG, и в WebP: после конвертации PNG
            # удаляются, и проверка по одному .png перегенерировала бы всё
            # заново — лишние кредиты на пустом месте.
            if dest.exists() or dest.with_suffix(".webp").exists():
                log.info("%s — уже есть, пропускаю", name)
                continue
            prompt = f"{subject}, {STYLE}"
            try:
                log.info("%s — генерирую (%s)", name, ratio)
                url, task_id = await kie.create_and_wait(
                    model=MODEL,
                    input={"prompt": prompt, "aspect_ratio": ratio,
                           "output_format": "png"},
                    max_wait=MAX_WAIT, poll_interval=POLL,
                )
                await _download(http, url, dest)
                log.info("%s — готово: %s (task %s)", name, dest, task_id)
                ok += 1
            except (KieError, httpx.HTTPError) as exc:
                log.error("%s — не получилось: %s", name, exc)
                failed += 1

    return ok, failed


def main() -> None:
    """Разбирает аргументы и запускает генерацию."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe", action="store_true",
                        help="сгенерировать только первый кадр (проба)")
    args = parser.parse_args()

    shots = SHOTS[:1] if args.probe else SHOTS
    log.info("Кадров к генерации: %d (~%d кредитов)", len(shots), len(shots) * 4)

    ok, failed = asyncio.run(generate(shots))
    log.info("Итог: готово %d, не вышло %d", ok, failed)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
