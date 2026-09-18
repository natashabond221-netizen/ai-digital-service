"""Собрать картинку к посту о песне-релизе студии.

Пост рассказывает, что первую песню студия написала про себя — про
ночи за кодом. Готовые фотографии лендинга сюда не годятся: там
свадьбы и застолья, они спорят со смыслом.

Поэтому сцена рисуется: ночь, тёмный экран, строка кода переходит в
звуковую волну. Это и есть мысль поста одним кадром — код превратился
в песню. Фотореализм тут не нужен, нужен знак.

Формат 1200x675 (16:9): ВК показывает такую в ленте целиком.

Запуск:
    python scripts/gen_vk_release_post.py
"""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / ".worktrees" / "landing" / "scripts" / "fonts"
OUT = Path.home() / "Desktop" / "Studio-документы" / "вк-группа"

SIZE = (1200, 675)

# Палитра дизайн-системы лендинга, не старого брендбука.
BG = (12, 13, 16)
INK = (242, 244, 248)
INK_2 = (168, 175, 188)
INK_3 = (134, 143, 157)
VIOLET = (139, 92, 246)
CYAN = (79, 168, 245)
WARM = (232, 183, 138)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    """Загрузить фирменный шрифт нужного размера.

    Args:
        name: Имя файла шрифта в `scripts/fonts` worktree лендинга.
        size: Кегль в пикселях.

    Returns:
        Готовый к отрисовке шрифт.

    Raises:
        RuntimeError: если файла шрифта нет на месте.
    """
    path = FONTS / name
    if not path.exists():
        raise RuntimeError(f"Нет шрифта {path}. Ожидается worktree лендинга.")
    return ImageFont.truetype(str(path), size)


def draw_night_glow(img: Image.Image) -> None:
    """Положить на фон свечение работающего ночью экрана.

    Единственный источник света в кадре — сам экран, поэтому свечение
    идёт снизу от строки кода, а не откуда попало: у света должен быть
    источник (правило дизайн-системы).

    Args:
        img: Холст, изменяется на месте.
    """
    w, h = img.size
    glow = Image.new("RGB", (w, h), BG)
    gd = ImageDraw.Draw(glow)
    gd.ellipse((w * 0.08, h * 0.42, w * 0.92, h * 0.98), fill=(38, 28, 66))
    gd.ellipse((w * 0.30, h * 0.52, w * 0.70, h * 0.86), fill=(50, 40, 88))
    img.paste(glow.filter(ImageFilter.GaussianBlur(120)), (0, 0))


def draw_code_to_wave(img: Image.Image, y: int) -> None:
    """Нарисовать переход строки кода в звуковую волну.

    Слева — код монospace-шрифтом, справа — та же линия, ставшая
    столбиками волны. Это метафора продукта в одном жесте: из
    написанного кода получается музыка.

    Args:
        img: Холст, изменяется на месте.
        y: Вертикальный центр строки.
    """
    d = ImageDraw.Draw(img)
    x = 96

    # Код слева. Моноширинный системный шрифт: кириллицы в нём нет, но
    # здесь только латиница и скобки.
    mono = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 31)
    parts = [
        ("song", CYAN),
        (" = ", INK_3),
        ("studio", VIOLET),
        (".", INK_3),
        ("write", INK),
        ("(", INK_3),
        ('"про себя"', WARM),
        (")", INK_3),
    ]
    for text, color in parts:
        d.text((x, y), text, font=mono, fill=color, anchor="lm")
        x += int(d.textlength(text, font=mono))

    # Волна справа: столбики растут и затухают, как затухающий звук.
    x += 34
    heights = [0.20, 0.45, 0.78, 1.0, 0.72, 0.95, 0.55, 0.85, 0.40,
               0.70, 0.30, 0.58, 0.22, 0.44, 0.16]
    bar_w, gap, peak = 11, 15, 52
    for i, k in enumerate(heights):
        # Ближние к коду столбики голубые — звук «рождается» из строки.
        color = CYAN if i < 4 else VIOLET
        bh = peak * k
        d.rounded_rectangle(
            (x, y - bh, x + bar_w, y + bh), radius=bar_w // 2, fill=color
        )
        x += bar_w + gap


def draw_brand_mark(img: Image.Image) -> None:
    """Поставить в правой части кадра крупный знак студии.

    Без него правая треть кадра оставалась пустой и картинка читалась
    как недовёрстанная. Знак тот же, что на аватаре сообщества, —
    звуковая волна с голубым пиком: материалы группы связываются одной
    деталью.

    Args:
        img: Холст, изменяется на месте.
    """
    w, h = img.size
    d = ImageDraw.Draw(img)

    # Свечение под знаком: источник света тот же экран, поэтому ореол
    # мягкий и холодный.
    halo = Image.new("RGB", (w, h), BG)
    hd = ImageDraw.Draw(halo)
    hd.ellipse((w * 0.66, h * 0.18, w * 1.02, h * 0.76), fill=(44, 32, 76))
    img.paste(
        Image.blend(img.copy(), halo.filter(ImageFilter.GaussianBlur(90)), 0.55),
        (0, 0),
    )
    d = ImageDraw.Draw(img)

    heights = [0.26, 0.52, 0.80, 1.0, 0.80, 0.52, 0.26]
    bar_w, gap, peak = 20, 20, 104
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = int(w * 0.845) - total // 2
    cy = int(h * 0.455)
    for i, k in enumerate(heights):
        color = CYAN if abs(i - len(heights) // 2) <= 1 else VIOLET
        bh = peak * k
        d.rounded_rectangle(
            (x, cy - bh, x + bar_w, cy + bh), radius=bar_w // 2, fill=color
        )
        x += bar_w + gap

    d.text(
        (int(w * 0.845), cy + 168),
        "ДО МУРАШЕК",
        font=font("manrope.ttf", 28),
        fill=INK_2,
        anchor="mm",
    )


def build() -> Path:
    """Собрать картинку к посту о песне-релизе.

    Returns:
        Путь к сохранённому файлу.
    """
    w, h = SIZE
    img = Image.new("RGB", SIZE, BG)
    draw_night_glow(img)
    draw_brand_mark(img)

    d = ImageDraw.Draw(img)

    # Заголовок повторяет первую строку поста: человек в ленте видит
    # картинку раньше текста, и мысль должна дойти уже с неё.
    d.text((96, 142), "Первую песню", font=font("playfair.ttf", 82), fill=INK)
    d.text((96, 238), "студия написала", font=font("playfair.ttf", 82), fill=INK)
    d.text((96, 334), "про себя", font=font("playfair.ttf", 82), fill=WARM)

    draw_code_to_wave(img, 492)

    # Строка из песни — доказательство вместо описания.
    d.text(
        (96, 572),
        "«Ночь и кофе, свет экрана,",
        font=font("manrope.ttf", 26),
        fill=INK_2,
    )
    d.text(
        (96, 610),
        "Месяц целый — и вот он, полёт»",
        font=font("manrope.ttf", 26),
        fill=INK_2,
    )

    # Неоновая кромка снизу — общая деталь всех материалов группы.
    img.paste(Image.new("RGB", (w, 4), VIOLET), (0, h - 4))

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "пост-релиз-песни-1200x675.png"
    img.save(path)
    logger.info("Картинка к посту о релизе: %s", path)
    return path


if __name__ == "__main__":
    build()
