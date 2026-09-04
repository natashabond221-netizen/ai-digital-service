"""Проба сборщика кадра на СОХРАННОСТЬ ЛИЦ (Seedream 5 Lite).

Зачем. Прод-жалоба 04.09.2026: qwen3 дорисовала герою волосы (у него
стрижка почти под машинку), а дочери сменила причёску. Это четвёртая
модель подряд с тем же дефектом, поэтому пятую проверяем ДО живого
клипа — одним-двумя кадрами вместо полного прогона на ~550 кредитов.

Что смотрим на результате:
    герой  — стрижка осталась короткой, волосы НЕ дорисованы;
    дочка  — длинные волнистые волосы и два хвостика с бантами на месте;
    оба    — лица узнаваемы, черты не перетекли между людьми, текста нет.

Стоимость: 2 кадра. Видео НЕ генерится (45 кр./сцена).

Запуск:
    python scripts/probe_clip_frame_faces.py --dry   # только промпты (0 кр)
    python scripts/probe_clip_frame_faces.py         # платный прогон
"""
from __future__ import annotations

import argparse
import asyncio
import os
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
    build_multiface_prompt)
from backend.agents.content.factory.media_clients import (  # noqa: E402
    upload_file)
from backend.services.kie_client import KieClient  # noqa: E402

SRC = ROOT / "scratchpad" / "multiface"
PHOTOS = {"hero": SRC / "hero.jpg", "guest:0": SRC / "child.jpg"}

# Случай 1 — герой один: главный маркер, дорисует ли модель ему волосы.
# Случай 2 — вдвоём с дочкой: заодно проверяем, не перетекают ли черты
# между лицами (дефект, пойманный на seedream 4.5 пробой 03.08).
CASES = [
    ("hero_solo", "герой на семейном празднике, тёплый вечерний свет",
     ["hero"]),
    ("hero_child", "герой и дочь вместе за праздничным столом, свечи",
     ["hero", "guest:0"]),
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
        input={"prompt": prompt, "image_urls": refs,
               "aspect_ratio": "9:16", "quality": cfg.CLIP_FRAME_QUALITY},
        max_wait=cfg.FRAME_MAX_WAIT, poll_interval=cfg.FRAME_POLL)
    print(f"[{name}] кадр: {url}")


async def main(dry: bool) -> None:
    """Гонит оба случая: герой один и герой с дочерью."""
    urls: dict[str, str] = {}
    if not dry:
        for role, path in PHOTOS.items():
            if not path.exists():
                raise SystemExit(f"нет файла {path}")
        print(f"⚠ ПЛАТНЫЙ прогон: 2 кадра, модель {cfg.CLIP_FRAME_MODEL}.\n")
        for role, path in PHOTOS.items():
            urls[role] = await upload_file(str(path))
            print(f"  {role}: {urls[role]}")

    client = KieClient(base_url=cfg.KIE_BASE_URL,
                       api_key=os.environ["KIE_API_KEY"])
    for name, prompt_ru, cast in CASES:
        await one(client, name, prompt_ru, cast, urls, dry=dry)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry", action="store_true", help="без вызова модели")
    asyncio.run(main(p.parse_args().dry))
