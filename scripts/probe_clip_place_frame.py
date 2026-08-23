"""Проба смешанного кадра: человек НА ФОНЕ места.

Зачем. Фича «клип из мест» (23.08) разрешает ставить человека на фото места
— ради этого сценария она и делалась («вы на фоне того самого перевала»).
Риск назван в спеке: две разные инструкции в одном промпте, и модель может
либо потерять место за человеком, либо дорисовать людей к пустому виду.
Проверяется дёшево — одним кадром до полного прогона.

Стоимость: 1-2 кадра × ~8 кредитов. Видео НЕ генерится (45 кр./сцена).

Запуск:
    python scripts/probe_clip_place_frame.py --dry   # только промпты (0 кр)
    python scripts/probe_clip_place_frame.py         # платный прогон
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
_env = ROOT / "backend" / ".env"
if not _env.exists():
    _env = ROOT.parents[1] / "backend" / ".env"
load_dotenv(_env)
sys.path.insert(0, str(ROOT))

from backend.agents.content.factory import media_config as cfg  # noqa: E402
from backend.agents.content.factory.clip_pipeline import (  # noqa: E402
    CLIP_NEGATIVE_PROMPT, build_multiface_prompt)
from backend.agents.content.factory.media_clients import (  # noqa: E402
    upload_file)
from backend.services.kie_client import KieClient  # noqa: E402

CASES = [
    ("mixed", "герой стоит на берегу и смотрит на маяк, вечерний свет",
     ["hero", "place:0"]),
    ("place_only", "маяк на скале, рассветный туман над водой", ["place:0"]),
]


async def one(client: KieClient, name: str, prompt_ru: str, cast: list[str],
              urls: dict[str, str], *, dry: bool) -> None:
    """Собирает один кадр и печатает ссылку на результат."""
    prompt = build_multiface_prompt(prompt_ru, cast)
    print(f"\n{'=' * 66}\n{name}  cast={cast}\n{'=' * 66}\n{prompt}\n")
    if dry:
        return
    # Параметры один в один как в build_frames: проба обязана проверять то,
    # что реально уйдёт в прод, а не похожий вызов.
    refs = [urls[r] for r in cast]
    url, _ = await client.create_and_wait(
        model=cfg.CLIP_FRAME_MODEL,
        input={"prompt": prompt, "image_urls": refs, "image_size": "9:16",
               "resolution": cfg.CLIP_FRAME_SIZE, "prompt_extend": False,
               "negative_prompt": CLIP_NEGATIVE_PROMPT},
        max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
    print(f"[{name}] кадр: {url}")


async def main(dry: bool) -> None:
    """Гонит оба случая: смешанный кадр и кадр из одного места."""
    scratch = Path("/private/tmp/claude-501/"
                   "-Users-mihailgorbunov-Desktop-Project-AI-gigital-service/"
                   "045efe46-bb7b-4ae8-a0cd-bc83e2b2fab7/scratchpad")
    hero = ROOT / "media/factory/clip/a2e4fa73-88db-449e-94c2-f0da7e54d6f5/photo_hero_0.jpg"
    place = scratch / "place_lighthouse.jpg"

    urls: dict[str, str] = {}
    if not dry:
        print("⚠ ПЛАТНЫЙ прогон: 2 кадра ≈ 16 кредитов. Ctrl+C для отмены.\n")
        urls["hero"] = await upload_file(str(hero))
        urls["place:0"] = await upload_file(str(place))
        print(f"референсы загружены:\n  {urls['hero']}\n  {urls['place:0']}")

    import os
    client = KieClient(base_url=cfg.KIE_BASE_URL,
                       api_key=os.environ["KIE_API_KEY"])
    for name, prompt_ru, cast in CASES:
        await one(client, name, prompt_ru, cast, urls, dry=dry)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry", action="store_true", help="без вызова модели")
    asyncio.run(main(p.parse_args().dry))
