"""Собрать картинку для карточки ссылки (Open Graph).

Это то, что видит человек, когда ссылку на лендинг кидают в чат. Наш
продукт дарят и пересылают — карточка работает как витрина, поэтому
собирается из настоящего кадра сайта, а не из логотипа на пустом фоне.

Почему Pillow, а не модель: текст на карточке обязан совпадать с
заголовком сайта слово в слово, а кириллицу модели пишут криво. Буквы
рисуем шрифтом, фон берём готовый.

Формат JPG намеренно: WebP в превью показывают не все мессенджеры, а
карточка, которая не отрисовалась, хуже отсутствующей.

Запуск:
    python scripts/gen_og_image.py
"""

from __future__ import annotations

import logging
import sys
import urllib.request
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

# Размер карточки. 1200x630 — то, что ждут Telegram, ВКонтакте, WhatsApp
# и поисковики; при других пропорциях превью обрезается непредсказуемо.
WIDTH, HEIGHT = 1200, 630

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "frontend" / "landing" / "assets"
SOURCE = ASSETS / "photos" / "hug.webp"
TARGET = ASSETS / "og-cover.jpg"

FONTS_DIR = ROOT / "scripts" / "fonts"
FONT_URLS = {
    "playfair.ttf": (
        "https://github.com/google/fonts/raw/main/ofl/playfairdisplay/"
        "PlayfairDisplay%5Bwght%5D.ttf"
    ),
    "manrope.ttf": (
        "https://github.com/google/fonts/raw/main/ofl/manrope/Manrope%5Bwght%5D.ttf"
    ),
}

# Цвета из дизайн-системы лендинга, не выдуманные заново.
INK = (242, 244, 248)
INK_2 = (168, 175, 188)
WARM = (232, 183, 138)


def ensure_fonts() -> dict[str, Path]:
    """Скачать шрифты, если их ещё нет.

    Шрифты под лицензией OFL, лежат рядом со скриптом и на сайт не
    отдаются — в `assets/fonts/` для браузера свои, урезанные woff2.

    Returns:
        Имя файла -> путь к нему.

    Raises:
        RuntimeError: если шрифт не скачался и его нет локально.
    """
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    for name, url in FONT_URLS.items():
        path = FONTS_DIR / name
        if not path.exists():
            logger.info("Скачиваю %s", name)
            try:
                with urllib.request.urlopen(url, timeout=30) as resp:  # noqa: S310
                    path.write_bytes(resp.read())
            except OSError as exc:  # сеть может отвалиться
                raise RuntimeError(f"не скачался шрифт {name}: {exc}") from exc
        paths[name] = path

    return paths


def load_font(path: Path, size: int, weight: int) -> ImageFont.FreeTypeFont:
    """Загрузить вариативный шрифт с нужной насыщенностью.

    Оба шрифта вариативные: без явной установки оси `wght` Manrope
    рисуется ExtraLight и на фото не читается.

    Args:
        path: Файл шрифта.
        size: Кегль в пикселях.
        weight: Насыщенность, 400 — обычный, 600 — полужирный.

    Returns:
        Готовый шрифт.
    """
    font = ImageFont.truetype(str(path), size)
    try:
        font.set_variation_by_axes([weight])
    except (AttributeError, OSError):
        # Сборка Pillow без поддержки вариативных осей — рисуем как есть.
        logger.warning("вариативные оси недоступны, вес %s не применён", weight)
    return font


def build_background(source: Path) -> Image.Image:
    """Обрезать фото под размер карточки без растяжения.

    Args:
        source: Исходный кадр.

    Returns:
        Изображение ровно WIDTH x HEIGHT.

    Raises:
        FileNotFoundError: если исходного кадра нет.
    """
    if not source.exists():
        raise FileNotFoundError(f"нет исходного кадра: {source}")

    img = Image.open(source).convert("RGB")
    scale = max(WIDTH / img.width, HEIGHT / img.height)
    new_size = (round(img.width * scale), round(img.height * scale))
    img = img.resize(new_size, Image.LANCZOS)

    # Кадрируем от верхней трети: лица на портретных снимках выше центра,
    # обрезка по середине срезала бы головы.
    left = (img.width - WIDTH) // 2
    top = max(0, (img.height - HEIGHT) // 3)
    return img.crop((left, top, left + WIDTH, top + HEIGHT))


def darken_left(img: Image.Image) -> Image.Image:
    """Затемнить левую часть под текст.

    Без затемнения светлый текст на светлом кадре не читается. Градиент,
    а не сплошная плашка: плашка выглядит как наклейка поверх фото.

    Args:
        img: Фон карточки.

    Returns:
        Тот же кадр с затемнением слева.
    """
    veil = Image.new("L", (WIDTH, 1))
    for x in range(WIDTH):
        # Слева почти непрозрачно, к правому краю сходит на нет.
        t = min(1.0, max(0.0, (x - 40) / (WIDTH * 0.72)))
        veil.putpixel((x, 0), int(225 * (1 - t) ** 1.6))
    veil = veil.resize((WIDTH, HEIGHT))

    dark = Image.new("RGB", (WIDTH, HEIGHT), (10, 11, 14))
    return Image.composite(dark, img, veil.point(lambda v: v))


def draw_text(img: Image.Image, fonts: dict[str, Path]) -> Image.Image:
    """Написать заголовок и подпись.

    Текст повторяет первый экран сайта: человек, перешедший по ссылке,
    должен увидеть то же обещание, что и в превью.

    Args:
        img: Фон с затемнением.
        fonts: Пути к шрифтам.

    Returns:
        Готовая карточка.
    """
    draw = ImageDraw.Draw(img)

    title = load_font(fonts["playfair.ttf"], 62, 500)
    lead = load_font(fonts["manrope.ttf"], 27, 400)
    brand = load_font(fonts["manrope.ttf"], 22, 600)

    x = 72
    draw.text((x, 96), "Studio Digital", font=brand, fill=WARM)

    lines = ["Песня, которой", "ни у кого", "больше не будет"]
    y = 170
    for line in lines:
        draw.text((x, y), line, font=title, fill=INK)
        y += 78

    y += 26
    for line in ["Расскажите о человеке и загрузите фотографии —", "через двадцать минут готовы песня и клип."]:
        draw.text((x, y), line, font=lead, fill=INK_2)
        y += 40

    return img


def main() -> int:
    """Собрать карточку и записать её в assets.

    Returns:
        0 при успехе, 1 при ошибке.
    """
    try:
        fonts = ensure_fonts()
        img = build_background(SOURCE)
        img = darken_left(img)
        img = draw_text(img, fonts)
    except (RuntimeError, FileNotFoundError, OSError) as exc:
        logger.error("не собралось: %s", exc)
        return 1

    # quality=88: на 1200x630 разница с 92 незаметна, а вес меньше.
    # Мессенджеры тянут карточку на каждый показ ссылки.
    img.save(TARGET, "JPEG", quality=88, optimize=True, dpi=(72, 72))
    size_kb = TARGET.stat().st_size / 1024
    logger.info("Готово: %s (%d x %d, %.0f КБ)", TARGET, WIDTH, HEIGHT, size_kb)
    return 0


if __name__ == "__main__":
    sys.exit(main())
