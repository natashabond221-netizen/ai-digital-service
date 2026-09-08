#!/usr/bin/env python3
"""Кадрирование фото героя в вертикальный портрет 9:16 для image-to-video.

Модель grok-imagine-video-1-5-preview берёт присланное изображение как ПЕРВЫЙ
КАДР, а не как отдельный референс лица. Поэтому склейка ракурсов протекала в
первую секунду видео, а смена композиции с горизонтальной полоски на вертикаль
давала рывок. Одиночный портрет в формате самого видео (9:16) убирает и то и
другое: стартовый кадр уже вертикальный, перестраивать нечего.

Использование:
    .venv/bin/python scripts/crop_portrait.py scratchpad/IMG_1148.jpeg \
        -o scratchpad/hero_single.jpg

Кадр берётся по центру верхней части снимка (лицо на селфи обычно там),
смещение регулируется --top.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageOps


def crop_916(src: Path, out: Path, height: int, top: float) -> Path:
    """Вырезает из фото вертикальный кадр 9:16 и масштабирует под height.

    Args:
        src: Путь к исходному фото.
        out: Путь для сохранения результата (JPEG).
        height: Высота итогового кадра в пикселях; ширина = height * 9 / 16.
        top: Доля высоты исходника, с которой начинается кадр (0.0 — от самого
            верха, 1.0 — кадр прижат к низу). Значения вне допустимого
            диапазона подрезаются.

    Returns:
        Путь к сохранённому файлу.
    """
    img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")

    # Максимальный кадр 9:16, помещающийся в исходник.
    crop_h = min(img.height, round(img.width * 16 / 9))
    crop_w = round(crop_h * 9 / 16)

    left = (img.width - crop_w) // 2  # по центру: лицо на селфи по центру кадра
    max_top = img.height - crop_h
    upper = round(max(0.0, min(1.0, top)) * max_top)

    crop = img.crop((left, upper, left + crop_w, upper + crop_h))
    crop = crop.resize((round(height * 9 / 16), height), Image.LANCZOS)

    out.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out, "JPEG", quality=92)
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description="Кадрирование героя в 9:16.")
    ap.add_argument("photo", type=Path, help="исходное фото (анфас)")
    ap.add_argument("-o", "--out", type=Path,
                    default=Path("scratchpad/hero_single.jpg"))
    ap.add_argument("--height", type=int, default=1280, help="высота кадра, px")
    ap.add_argument("--top", type=float, default=0.0,
                    help="доля высоты, с которой начать кадр (0.0 = сверху)")
    args = ap.parse_args()

    if not args.photo.exists():
        raise SystemExit(f"нет файла: {args.photo}")

    result = crop_916(args.photo, args.out, args.height, args.top)
    final = Image.open(result)
    print(f"✅ {result}  {final.width}x{final.height}px")


if __name__ == "__main__":
    main()
