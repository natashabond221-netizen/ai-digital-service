"""Собрать карточки товаров для группы ВКонтакте «До мурашек».

Почему Pillow, а не генеративная модель: на карточке стоит цена, а
цифры и кириллицу модели пишут с ошибками — ошибка в цене стоит
доверия и денег. Буквы и цифры рисуем шрифтом, тёплый фон берём из
готовых фотографий лендинга.

Три карточки стоят в витрине сообщества в ряд и должны читаться как
одна серия: одинаковая композиция (тёмный верх с названием и ценой,
тёплая фотография снизу под растушёвкой), разные — фотография,
акцентный знак и текст.

ВК показывает товар в ленте мелко и режет края, поэтому весь текст
живёт в центральных 80% ширины, а кегли крупные — название 76,
цена 104. Мелкие подписи в таком размере в ленте не прочитать, их и
не даём больше одной строки.

Запуск:
    python scripts/gen_vk_products.py
"""

from __future__ import annotations

import logging
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
PHOTOS = ROOT / ".worktrees" / "landing" / "frontend" / "landing" / "assets" / "photos"
FONTS = ROOT / ".worktrees" / "landing" / "scripts" / "fonts"
OUT = Path.home() / "Desktop" / "Studio-документы" / "вк-группа"

# ВК кадрирует карточку товара в ленте по квадрату, поэтому сразу
# рисуем квадрат — тогда обрезки не будет вовсе.
CARD = (1000, 1000)

# Палитра дизайн-системы лендинга — та же, что в gen_vk_branding.py.
BG = (12, 13, 16)
INK = (242, 244, 248)
INK_2 = (168, 175, 188)
VIOLET = (139, 92, 246)
CYAN = (79, 168, 245)
WARM = (232, 183, 138)

# Границы безопасной зоны: центральные 80% ширины.
SAFE_L = int(CARD[0] * 0.10)
SAFE_R = int(CARD[0] * 0.90)

# Доля высоты, ниже которой начинается фотография. Верх отдан тексту.
# 0.50 вместо 0.56: полоса выше, лица целиком входят в кадр и нижняя
# граница карточки проходит по плечам, а не по подбородкам.
PHOTO_TOP = 0.50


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


def paste_photo(img: Image.Image, name: str) -> None:
    """Положить тёплую фотографию в низ карточки под растушёвкой.

    Фотография режется по центру по горизонтали и берётся из верхней
    части кадра: на фотографиях лендинга лица в верхней половине, а
    низ — это стол, руки, интерьер.

    Args:
        img: Холст карточки, изменяется на месте.
        name: Имя файла фотографии без расширения.
    """
    w, h = CARD
    top = int(h * PHOTO_TOP)
    ph = h - top

    src = Image.open(PHOTOS / f"{name}.webp").convert("RGB")
    scale = max(w / src.width, ph / src.height)
    src = src.resize((int(src.width * scale) + 1, int(src.height * scale) + 1))
    left = (src.width - w) // 2

    # Доля излишка, на которую сдвигается окно кадрирования вниз.
    # Значение выверено глазами по трём фотографиям: при 0.1 в полосу
    # попадали потолок и небо, при 0.82 — обезглавленные фигуры.
    # Четверть ставит лица в верхнюю часть полосы целиком.
    off = (src.height - ph) // 4
    img.paste(src.crop((left, off, left + w, off + ph)), (0, top))

    # Растушёвка: сверху фотография полностью уходит в фон, к низу
    # открывается. Так шва между текстовой частью и фото не видно.
    # Порог 30 — компромисс: ниже фотография светлеет и спорит с
    # текстом, выше тёмные кадры вроде birthday уходят в грязь.
    veil = Image.new("L", (w, ph), 0)
    vd = ImageDraw.Draw(veil)
    for y in range(ph):
        vd.line((0, y, w, y), fill=max(30, 255 - int(y * 1.35)))
    img.paste(Image.new("RGB", (w, ph), BG), (0, top), veil)


def draw_wave(img: Image.Image, cy: int) -> None:
    """Нарисовать знак-волну — тот же, что на аватаре сообщества.

    Столбики растут к центру: продукт называется по реакции человека,
    а не по технологии.

    Args:
        img: Холст карточки, изменяется на месте.
        cy: Вертикальный центр знака в пикселях.
    """
    d = ImageDraw.Draw(img)
    heights = [0.24, 0.48, 0.76, 1.0, 0.76, 0.48, 0.24]
    bar_w, gap, peak = 13, 13, 34
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = (CARD[0] - total) // 2
    for i, k in enumerate(heights):
        # Центральные столбики голубые — «мурашка» на пике.
        color = CYAN if abs(i - len(heights) // 2) <= 1 else VIOLET
        d.rounded_rectangle(
            (x, cy - peak * k, x + bar_w, cy + peak * k),
            radius=bar_w // 2,
            fill=color,
        )
        x += bar_w + gap


def draw_frame(img: Image.Image, cy: int) -> None:
    """Нарисовать знак кадра — рамку с перфорацией киноплёнки.

    Отличает карточку клипа от карточки песни на расстоянии: волна
    читается как звук, рамка с зубцами — как видео.

    Args:
        img: Холст карточки, изменяется на месте.
        cy: Вертикальный центр знака в пикселях.
    """
    d = ImageDraw.Draw(img)
    fw, fh = 150, 84
    x1 = (CARD[0] - fw) // 2
    y1 = cy - fh // 2
    d.rounded_rectangle((x1, y1, x1 + fw, y1 + fh), radius=10, outline=VIOLET, width=4)

    # Перфорация по бокам — четыре зубца на сторону, как на 35 мм.
    for i in range(4):
        py = y1 + 13 + i * 19
        d.rounded_rectangle((x1 + 9, py, x1 + 21, py + 10), radius=3, fill=VIOLET)
        d.rounded_rectangle((x1 + fw - 21, py, x1 + fw - 9, py + 10), radius=3, fill=VIOLET)

    # Треугольник play в центре кадра — голубой, как пик волны.
    cx = CARD[0] // 2
    d.polygon([(cx - 13, cy - 17), (cx - 13, cy + 17), (cx + 17, cy)], fill=CYAN)


def draw_wave_and_frame(img: Image.Image, cy: int) -> None:
    """Нарисовать оба знака рядом — для карточки связки.

    Связка продаётся тем, что в ней и то и другое, поэтому знак у неё
    составной: волна слева, кадр справа, между ними плюс.

    Args:
        img: Холст карточки, изменяется на месте.
        cy: Вертикальный центр знака в пикселях.
    """
    d = ImageDraw.Draw(img)
    cx = CARD[0] // 2

    # Волна слева от центра, компактнее одиночной.
    heights = [0.3, 0.6, 1.0, 0.6, 0.3]
    bar_w, gap, peak = 12, 12, 32
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = cx - 56 - total
    for i, k in enumerate(heights):
        color = CYAN if i == len(heights) // 2 else VIOLET
        d.rounded_rectangle(
            (x, cy - peak * k, x + bar_w, cy + peak * k),
            radius=bar_w // 2,
            fill=color,
        )
        x += bar_w + gap

    d.text((cx, cy), "+", font=font("manrope.ttf", 56), fill=INK_2, anchor="mm")

    # Кадр справа от центра.
    fw, fh = 116, 70
    x1, y1 = cx + 56, cy - fh // 2
    d.rounded_rectangle((x1, y1, x1 + fw, y1 + fh), radius=9, outline=VIOLET, width=4)
    for i in range(3):
        py = y1 + 12 + i * 18
        d.rounded_rectangle((x1 + 8, py, x1 + 18, py + 9), radius=3, fill=VIOLET)
        d.rounded_rectangle((x1 + fw - 18, py, x1 + fw - 8, py + 9), radius=3, fill=VIOLET)
    fcx = x1 + fw // 2
    d.polygon([(fcx - 10, cy - 14), (fcx - 10, cy + 14), (fcx + 14, cy)], fill=CYAN)


def build_card(
    filename: str,
    title: str,
    price: str,
    note: str,
    photo: str,
    sign: str,
) -> Path:
    """Собрать одну карточку товара 1000x1000.

    Порядок слоёв снизу вверх: фон, фотография под растушёвкой,
    фиолетовое свечение под знаком (у свечения должен быть источник —
    правило дизайн-системы), знак, тексты.

    Args:
        filename: Имя итогового файла с расширением.
        title: Название товара, Playfair, 76 px.
        price: Цена строкой ровно так, как её показывают клиенту.
        note: Мелкая строка-уточнение под ценой.
        photo: Имя фотографии лендинга без расширения.
        sign: Знак товара — `wave`, `frame` или `both`.

    Returns:
        Путь к сохранённому файлу.
    """
    w, h = CARD
    img = Image.new("RGB", CARD, BG)

    paste_photo(img, photo)

    # Свечение под знаком: источник света в верхней части карточки.
    halo = Image.new("RGB", CARD, BG)
    ImageDraw.Draw(halo).ellipse((w * 0.22, 60, w * 0.78, 330), fill=(44, 31, 74))
    glow = halo.filter(ImageFilter.GaussianBlur(70))
    # Накладываем только верхнюю треть, чтобы свечение не осветлило
    # фотографию и не смазало границу растушёвки.
    img.paste(glow.crop((0, 0, w, int(h * 0.40))), (0, 0))

    {"wave": draw_wave, "frame": draw_frame, "both": draw_wave_and_frame}[sign](
        img, 190
    )

    d = ImageDraw.Draw(img)
    d.text((w // 2, 335), title, font=font("playfair.ttf", 76), fill=INK, anchor="mm")
    d.text((w // 2, 430), price, font=font("manrope.ttf", 104), fill=WARM, anchor="mm")
    d.text((w // 2, 510), note, font=font("manrope.ttf", 36), fill=INK_2, anchor="mm")

    # Тонкая неоновая кромка снизу — общая для всех трёх карточек
    # деталь, она и связывает их в серию в витрине. Приподнята над
    # краем: вплотную к границе она читается как дефект обрезки.
    img.paste(Image.new("RGB", (SAFE_R - SAFE_L, 5), VIOLET), (SAFE_L, h - 34))

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / filename
    img.save(path)
    logger.info("Карточка: %s", path)
    return path


if __name__ == "__main__":
    # Фотографии подобраны по смыслу товара: свечи и подарок — повод
    # для песни; стена с рамками — буквально «из ваших фотографий»;
    # свадьба — самый большой повод под самый дорогой пакет.
    build_card(
        "товар-песня-1000x1000.png",
        "Песня в подарок",
        "490 ₽",
        "про конкретного человека",
        "birthday",
        "wave",
    )
    build_card(
        "товар-клип-1000x1000.png",
        "Клип в подарок",
        "1 490 ₽",
        "из ваших фотографий",
        "anniversary",
        "frame",
    )
    build_card(
        "товар-песня-клип-1000x1000.png",
        "Песня + клип",
        "3 490 ₽",
        "полный подарок",
        "wedding",
        "both",
    )
    # Пакет ведущим: цифры и формулировка взяты с живого лендинга
    # (7 900 ₽/мес, 8 песен и 8 клипов) — в витрине ВК и на сайте
    # клиент не должен видеть разные условия. Фотография «друзья»:
    # ведущий работает с компанией, а не с парой.
    build_card(
        "товар-vedushchim-1000x1000.png",
        "Для ведущих",
        "7 900 ₽/мес",
        "8 песен и 8 клипов",
        "friends",
        "both",
    )
