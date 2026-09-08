#!/usr/bin/env python3
"""Склейка ракурсов лица в одну горизонтальную полоску для image-to-video.

Модель grok-imagine-video-1-5-preview принимает только ОДНО изображение
(image_urls maxItems=1). Чтобы дать ей несколько ракурсов одного человека,
клеим 2-3 фото (анфас / три четверти / профиль) в один файл-полоску.

Использование:
    .venv/bin/python scripts/splice_faces.py фас.jpg четверть.jpg профиль.jpg
    .venv/bin/python scripts/splice_faces.py a.jpg b.jpg -o hero1.jpg --height 720

Порядок аргументов = порядок ракурсов слева направо.
Все фото приводятся к одной высоте, склеиваются без рамок, результат — JPEG.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageOps


def splice(paths: list[Path], out: Path, height: int, gap: int, bg: str) -> Path:
    """Склеивает изображения в горизонтальную полоску одинаковой высоты.

    Args:
        paths: Пути к исходным фото в порядке слева направо.
        out: Путь для сохранения результата (JPEG).
        height: Высота полоски в пикселях; все фото масштабируются под неё.
        gap: Зазор между фото в пикселях (0 = впритык).
        bg: Цвет фона/зазора (имя или #hex).

    Returns:
        Путь к сохранённому файлу.
    """
    imgs: list[Image.Image] = []
    for p in paths:
        img = Image.open(p)
        img = ImageOps.exif_transpose(img)  # учесть поворот с телефона
        img = img.convert("RGB")
        ratio = height / img.height
        img = img.resize((max(1, round(img.width * ratio)), height), Image.LANCZOS)
        imgs.append(img)

    total_w = sum(i.width for i in imgs) + gap * (len(imgs) - 1)
    strip = Image.new("RGB", (total_w, height), bg)
    x = 0
    for img in imgs:
        strip.paste(img, (x, 0))
        x += img.width + gap

    out.parent.mkdir(parents=True, exist_ok=True)
    strip.save(out, "JPEG", quality=92)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Склейка ракурсов лица в полоску.")
    ap.add_argument("photos", nargs="+", type=Path, help="2-3 фото, слева направо")
    ap.add_argument("-o", "--out", type=Path, default=Path("scratchpad/splice.jpg"))
    ap.add_argument("--height", type=int, default=720, help="высота полоски, px")
    ap.add_argument("--gap", type=int, default=0, help="зазор между фото, px")
    ap.add_argument("--bg", default="white", help="цвет фона/зазора")
    args = ap.parse_args()

    for p in args.photos:
        if not p.exists():
            raise SystemExit(f"нет файла: {p}")

    result = splice(args.photos, args.out, args.height, args.gap, args.bg)
    final = Image.open(result)
    print(f"✅ {result}  {final.width}x{final.height}px")


if __name__ == "__main__":
    main()
