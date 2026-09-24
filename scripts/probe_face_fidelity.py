#!/usr/bin/env python3
"""Живая проба: держатся ли лица после кадрирования и нового промпта.

Снимает ОДНУ сцену (~38 кр. ≈ 19 ₽) на реальных фото с камеры айфона —
тех самых, на которых прод-ревью 2026-09-21 поймало «увеличились носы».
Полный клип для проверки не нужен: дефект виден на первой же сцене.

Сравнивать глазами надо ровно одно: узнаётся ли человек. Всё остальное
(сюжет, монтаж, субтитры) к этой правке отношения не имеет.

⚠ ПЛАТНЫЙ ВЫЗОВ — стоп-точка по CLAUDE.md. Запускает только Михаил.

    .venv/bin/python scripts/probe_face_fidelity.py фото1.jpg фото2.jpg \
        --scene "Сергей и Анна танцуют на веранде, закат" \
        --names Сергей,Анна
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.agents.content.factory import media_config as cfg  # noqa: E402
from backend.agents.content.factory.clip_pipeline import (  # noqa: E402
    build_scene_prompt)
from backend.agents.content.factory.media_clients import (  # noqa: E402
    fetch_credits, generate_video_seedance, upload_file)
from backend.core.face_crop import crop_to_face, detect_face  # noqa: E402


async def main() -> None:
    """Готовит фото, показывает смету и снимает одну сцену."""
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("photos", nargs="+", type=Path, help="фото участников")
    ap.add_argument("--scene", required=True, help="что происходит в кадре")
    ap.add_argument("--names", default="", help="имена через запятую")
    ap.add_argument("--out", type=Path, default=Path("scratchpad/face_probe"))
    ap.add_argument("--yes", action="store_true",
                    help="не спрашивать подтверждение траты")
    args = ap.parse_args()

    if len(args.photos) > 2:
        raise SystemExit("больше двух лиц в кадре не ставим (MAX_CAST_PER_SCENE)")

    names = [n.strip() for n in args.names.split(",") if n.strip()]
    roles = ["hero"] + [f"guest:{i}" for i in range(len(args.photos) - 1)]
    name_map = {r: n for r, n in zip(roles, names)}

    args.out.mkdir(parents=True, exist_ok=True)

    # Кадрируем и сразу показываем, что получилось: если детектор промахнулся,
    # платить за сцену незачем.
    urls: list[str] = []
    for idx, src in enumerate(args.photos, 1):
        if not src.exists():
            raise SystemExit(f"нет файла: {src}")
        raw = src.read_bytes()
        from io import BytesIO

        from PIL import Image, ImageOps

        img = ImageOps.exif_transpose(Image.open(BytesIO(raw))).convert("RGB")
        box = detect_face(img)
        cropped = crop_to_face(raw)
        dest = args.out / f"crop_{idx}{src.suffix or '.jpg'}"
        dest.write_bytes(cropped)
        shot = Image.open(BytesIO(cropped))
        status = "лицо найдено" if box else "⚠ ЛИЦО НЕ НАЙДЕНО, фото как есть"
        print(f"  {src.name}: {img.width}x{img.height} → "
              f"{shot.width}x{shot.height}  {status}")
        urls.append(str(dest))

    prompt = build_scene_prompt(args.scene, roles, names=name_map)
    print(f"\nПромпт ({len(prompt)} символов):\n{prompt}\n")

    cost = round(cfg.CLIP_SCENE_SEC * 3.8)
    try:
        left = await fetch_credits()
        print(f"На счету KIE: {left} кр. Сцена обойдётся ≈ {cost} кр. "
              f"(≈ {cost * 0.5:.0f} ₽)")
    except Exception as exc:
        print(f"остаток кредитов не прочитан: {exc}")

    if not args.yes:
        if input("Снимаем? [y/N] ").strip().lower() not in ("y", "yes", "да"):
            print("отменено, деньги не потрачены")
            return

    print("гружу фото на хост…")
    hosted = [await upload_file(u) for u in urls]
    print("снимаю сцену…")
    video = await generate_video_seedance(prompt, image_urls=hosted)
    print(f"\n✅ готово: {video}")
    print(f"кадрированные фото: {args.out}")


if __name__ == "__main__":
    asyncio.run(main())
