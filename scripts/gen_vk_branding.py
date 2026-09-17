"""Собрать аватар и обложку для группы ВКонтакте «До мурашек».

Почему Pillow, а не генеративная модель: на обложке есть название и
цены, а кириллицу модели пишут с ошибками — в шапке группы это стоит
доверия. Буквы рисуем шрифтом, тёплый фон берём из готовых фотографий
лендинга (они уже куплены/сгенерированы и одобрены).

Композиция follows дизайн-систему лендинга (вариант В): холодная
технологичная оправа — тёмное стекло с неоновой кромкой — вокруг
тёплого человеческого содержимого. Плеер на обложке настоящий по
пропорциям, не фейковый интерфейс ради красоты: он показывает, что
продукт отдаёт трек.

Запуск:
    python scripts/gen_vk_branding.py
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

# Размеры, которые ждёт ВКонтакте. Обложка 1590x400 — десктоп; ВК сам
# кадрирует её под мобильный по центру, поэтому всё важное держим в
# середине по вертикали. Аватар квадратный, отображается кругом.
COVER = (1590, 400)
# Мобильная обложка вертикальная, сторис-формат. Нижние ~250 px ВК
# перекрывает аватаром, названием сообщества и кнопками — там ничего
# важного не размещаем.
MOBILE = (1080, 1920)
# Картинка к посту. 1200x675 (16:9) — ВК показывает её в ленте целиком,
# не обрезая по бокам, в отличие от квадрата.
POST = (1200, 675)
AVATAR = (1000, 1000)

# Палитра дизайн-системы лендинга (docs/design/landing-design-system.md).
# Старый брендбук с неоновым фиолетовым на #0b0518 заменён — см. память
# landing-design-system-decisions.
BG = (12, 13, 16)
SURFACE = (26, 29, 35)
INK = (242, 244, 248)
INK_2 = (168, 175, 188)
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


def photo_strip(width: int, height: int, names: list[str]) -> Image.Image:
    """Собрать ленту из фотографий лендинга под всю ширину обложки.

    Фотографии режутся по центру: лица на них расположены в середине
    кадра, боковая обрезка их не задевает.

    Args:
        width: Итоговая ширина ленты в пикселях.
        height: Итоговая высота ленты в пикселях.
        names: Имена файлов без расширения в порядке слева направо.

    Returns:
        Склеенная лента размером width x height.
    """
    cell = width // len(names)
    strip = Image.new("RGB", (width, height), BG)
    for i, name in enumerate(names):
        im = Image.open(PHOTOS / f"{name}.webp").convert("RGB")
        scale = max(cell / im.width, height / im.height)
        im = im.resize((int(im.width * scale) + 1, int(im.height * scale) + 1))
        left = (im.width - cell) // 2
        top = (im.height - height) // 2
        strip.paste(im.crop((left, top, left + cell, top + height)), (i * cell, 0))
    return strip


def draw_player(
    img: Image.Image, box: tuple[int, int, int, int], progress: float = 0.42
) -> None:
    """Нарисовать панель плеера поверх обложки.

    Плеер — это обещание продукта в одном кадре: человек видит, что на
    выходе получит трек, который можно включить. Рисуется как
    подсвеченное стекло: светится кромка панели, а не элементы внутри
    (правило дизайн-системы — у свечения должен быть источник).

    Args:
        img: Холст обложки, изменяется на месте.
        box: Прямоугольник панели (x1, y1, x2, y2).
        progress: Доля проигранного трека от 0 до 1 для позиции бегунка.
    """
    x1, y1, x2, y2 = box
    panel = Image.new("RGBA", (x2 - x1, y2 - y1), (*SURFACE, 235))
    img.paste(panel, (x1, y1), panel)

    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=18, outline=(*VIOLET, 120), width=2)

    # Кнопка play: круг с треугольником.
    cy = (y1 + y2) // 2
    r = 26
    bx = x1 + 34
    d.ellipse((bx, cy - r, bx + 2 * r, cy + r), fill=VIOLET)
    d.polygon(
        [(bx + r - 7, cy - 12), (bx + r - 7, cy + 12), (bx + r + 13, cy)],
        fill=INK,
    )

    # Название трека и подпись.
    tx = bx + 2 * r + 24
    d.text((tx, cy - 26), "Наша песня", font=font("manrope.ttf", 25), fill=INK)
    d.text(
        (tx, cy + 6),
        "для Ани · годовщина",
        font=font("manrope.ttf", 19),
        fill=INK_2,
    )

    # Полоса прогресса.
    lx1, lx2 = tx, x2 - 130
    ly = cy + 42
    d.rounded_rectangle((lx1, ly, lx2, ly + 4), radius=2, fill=(70, 76, 88))
    px = lx1 + int((lx2 - lx1) * progress)
    d.rounded_rectangle((lx1, ly, px, ly + 4), radius=2, fill=CYAN)
    d.ellipse((px - 6, ly - 4, px + 6, ly + 8), fill=INK)

    d.text(
        (x2 - 104, cy - 10), "2:14", font=font("manrope.ttf", 20), fill=INK_2
    )


def build_cover() -> Path:
    """Собрать обложку сообщества 1590x400.

    Слева — название и цены на тёмном, справа — тёплые фотографии под
    градиентной растушёвкой, чтобы текст не спорил с картинкой. Поверх
    фотографий лежит плеер.

    Returns:
        Путь к сохранённому файлу.
    """
    img = Image.new("RGB", COVER, BG)
    w, h = COVER

    # Фотолента занимает правые две трети.
    strip_x = 830
    strip_w = 1296 - strip_x
    strip = photo_strip(strip_w, h, ["hug", "toast", "wedding"])
    img.paste(strip, (strip_x, 0))

    # Затемнение фотографий, чтобы белый текст читался, и мягкий переход
    # от тёмной левой части к фотографиям без видимого шва.
    veil = Image.new("L", (strip_w, h), 0)
    vd = ImageDraw.Draw(veil)
    for i in range(strip_w):
        # Слева непрозрачно, дальше приоткрываем фотографии.
        a = max(60, int(255 - i * 1.6))
        vd.line((i, 0, i, h), fill=a)
    dark = Image.new("RGB", (strip_w, h), BG)
    img.paste(dark, (strip_x, 0), veil)

    d = ImageDraw.Draw(img)

    # Левый отступ текста. ВК кадрирует обложку под телефон и под
    # компьютер по-разному и режет именно края — текст у самого края
    # обрезается (проверено в редакторе обложки ВК).
    # Слепые зоны по справке ВК: ~140 px с каждого края и ~85 px
    # сверху под системное меню. Замер по живому редактору обложки дал
    # ещё уже — 295..1296, его и берём: он строже официального.
    SAFE_L, SAFE_R = 295, 1296
    SAFE_TOP = 0
    SAFE_X = SAFE_L + 40

    # Название. Playfair — антиква из дизайн-системы, тёплая часть пары.
    d.text((SAFE_X, 84), "До мурашек", font=font("playfair.ttf", 60), fill=INK)
    d.text(
        (SAFE_X, 176),
        "Песня и клип в подарок",
        font=font("manrope.ttf", 27),
        fill=WARM,
    )
    d.text(
        (SAFE_X, 242),
        "Про конкретного человека:",
        font=font("manrope.ttf", 20),
        fill=INK_2,
    )
    d.text(
        (SAFE_X, 274),
        "его имя, ваша история, ваши фото",
        font=font("manrope.ttf", 20),
        fill=INK_2,
    )

    # Тонкая неоновая кромка снизу — «подсвеченное стекло» оправы.
    glow = Image.new("RGB", (SAFE_R - SAFE_L, 3), VIOLET)
    img.paste(glow, (SAFE_L, h - 3))

    draw_player(img, (strip_x - 30, h - 132, SAFE_R - 28, h - 34))

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "обложка-1590x400.png"
    img.save(path)
    logger.info("Обложка: %s", path)
    return path


def build_avatar() -> Path:
    """Собрать аватар сообщества 1000x1000.

    Знак — звуковая волна, у которой столбики к центру превращаются в
    вертикальную «мурашку»: продукт называется по реакции, а не по
    технологии. Отображается кругом, поэтому всё держим в центральном
    круге с запасом.

    Returns:
        Путь к сохранённому файлу.
    """
    size = AVATAR[0]
    img = Image.new("RGB", AVATAR, BG)
    d = ImageDraw.Draw(img)

    # Мягкое фиолетовое свечение из центра — источник света у знака.
    halo = Image.new("RGB", AVATAR, BG)
    hd = ImageDraw.Draw(halo)
    hd.ellipse((size * 0.18, size * 0.18, size * 0.82, size * 0.82), fill=(46, 32, 78))
    img.paste(halo.filter(ImageFilter.GaussianBlur(90)), (0, 0))
    d = ImageDraw.Draw(img)

    # Звуковая волна: высота столбиков растёт к центру.
    heights = [0.16, 0.30, 0.52, 0.78, 1.0, 0.78, 0.52, 0.30, 0.16]
    bar_w = 34
    gap = 26
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = (size - total) // 2
    cy = int(size * 0.42)
    peak = size * 0.20
    for i, k in enumerate(heights):
        bh = peak * k
        # Центральные столбики голубые — «мурашка» на пике.
        color = CYAN if abs(i - len(heights) // 2) <= 1 else VIOLET
        d.rounded_rectangle(
            (x, cy - bh, x + bar_w, cy + bh), radius=bar_w // 2, fill=color
        )
        x += bar_w + gap

    d.text(
        (size // 2, int(size * 0.70)),
        "ДО МУРАШЕК",
        font=font("manrope.ttf", 64),
        fill=INK,
        anchor="mm",
    )

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "аватар-1000x1000.png"
    img.save(path)
    logger.info("Аватар: %s", path)
    return path


def build_mobile_cover() -> Path:
    """Собрать вертикальную обложку для мобильного приложения 1080x1920.

    Показывается только на телефонах. ВКонтакте кадрирует края и
    перекрывает нижнюю часть своим интерфейсом — аватаром, названием
    сообщества и кнопками. Поэтому весь смысл держим в верхних двух
    третях и по центру, а низ отдаём под перекрытие: там только
    фотография без текста.

    Returns:
        Путь к сохранённому файлу.
    """
    w, h = MOBILE
    img = Image.new("RGB", (w, h), BG)

    # Фотография занимает низ: лица тёплые, они и продают.
    photo_top = int(h * 0.392)
    src = Image.open(PHOTOS / "hug.webp").convert("RGB")
    ph = h - photo_top
    scale = max(w / src.width, ph / src.height)
    src = src.resize((int(src.width * scale) + 1, int(src.height * scale) + 1))
    left = (src.width - w) // 2
    img.paste(src.crop((left, 0, left + w, ph)), (0, photo_top))

    # Растушёвка сверху вниз: текст стоит на тёмном, фотография
    # проступает ниже без видимого шва.
    veil = Image.new("L", (w, ph), 0)
    vd = ImageDraw.Draw(veil)
    for y in range(ph):
        vd.line((0, y, w, y), fill=max(60, 255 - int(y * 1.0)))
    img.paste(Image.new("RGB", (w, ph), BG), (0, photo_top), veil)

    d = ImageDraw.Draw(img)

    # Знак-волна вверху — та же метафора, что на аватаре.
    heights = [0.22, 0.45, 0.72, 1.0, 0.72, 0.45, 0.22]
    bar_w, gap, peak = 17, 15, 44
    total = len(heights) * bar_w + (len(heights) - 1) * gap
    x = (w - total) // 2
    cy = int(h * 0.125)
    for i, k in enumerate(heights):
        color = CYAN if abs(i - len(heights) // 2) <= 1 else VIOLET
        d.rounded_rectangle(
            (x, cy - peak * k, x + bar_w, cy + peak * k),
            radius=bar_w // 2,
            fill=color,
        )
        x += bar_w + gap

    d.text(
        (w // 2, int(h * 0.196)),
        "До мурашек",
        font=font("playfair.ttf", 96),
        fill=INK,
        anchor="mm",
    )
    d.text(
        (w // 2, int(h * 0.251)),
        "Песня и клип в подарок",
        font=font("manrope.ttf", 40),
        fill=WARM,
        anchor="mm",
    )

    d.text(
        (w // 2, int(h * 0.313)),
        "Про конкретного человека:",
        font=font("manrope.ttf", 34),
        fill=INK,
        anchor="mm",
    )
    d.text(
        (w // 2, int(h * 0.347)),
        "его имя, ваша история, ваши фото",
        font=font("manrope.ttf", 34),
        fill=INK,
        anchor="mm",
    )

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "обложка-мобильная-1080x1920.png"
    img.save(path)
    logger.info("Мобильная обложка: %s", path)
    return path

def build_pinned_post() -> Path:
    """Собрать картинку к закреплённому посту 1200x675.

    Текст поста уже всё рассказывает и перечисляет цены, поэтому
    картинка их не дублирует — она показывает продукт: обложку песни,
    которая у человека появится. Главная мысль поста — «не шаблон, где
    меняется имя» — вынесена одной фразой, остальное отдано лицам.

    Returns:
        Путь к сохранённому файлу.
    """
    w, h = POST
    img = Image.new("RGB", (w, h), BG)

    # Фотография занимает правую половину: слева говорим, справа
    # показываем, ради кого всё это делается.
    photo_x = int(w * 0.52)
    src = Image.open(PHOTOS / "toast.webp").convert("RGB")
    pw = w - photo_x
    scale = max(pw / src.width, h / src.height)
    src = src.resize((int(src.width * scale) + 1, int(src.height * scale) + 1))
    left = (src.width - pw) // 2
    top = (src.height - h) // 2
    img.paste(src.crop((left, top, left + pw, top + h)), (photo_x, 0))

    # Растушёвка слева направо, чтобы текст стоял на тёмном, а
    # фотография проступала без видимого шва.
    veil = Image.new("L", (pw, h), 0)
    vd = ImageDraw.Draw(veil)
    for i in range(pw):
        vd.line((i, 0, i, h), fill=max(55, 255 - int(i * 1.5)))
    img.paste(Image.new("RGB", (pw, h), BG), (photo_x, 0), veil)

    d = ImageDraw.Draw(img)
    x = 72

    # Знак-волна — та же метафора, что на аватаре и обложке.
    heights = [0.3, 0.6, 1.0, 0.6, 0.3]
    bar_w, gap, peak = 11, 10, 26
    bx = x
    cy = 92
    for i, k in enumerate(heights):
        color = CYAN if abs(i - 2) <= 1 else VIOLET
        d.rounded_rectangle(
            (bx, cy - peak * k, bx + bar_w, cy + peak * k),
            radius=bar_w // 2,
            fill=color,
        )
        bx += bar_w + gap

    d.text((x, 150), "Песня про", font=font("playfair.ttf", 62), fill=INK)
    d.text((x, 222), "конкретного", font=font("playfair.ttf", 62), fill=INK)
    d.text((x, 294), "человека", font=font("playfair.ttf", 62), fill=WARM)

    d.text(
        (x, 392),
        "Не шаблон, где меняется имя.",
        font=font("manrope.ttf", 25),
        fill=INK_2,
    )
    d.text(
        (x, 428),
        "Вы рассказываете про него —",
        font=font("manrope.ttf", 25),
        fill=INK_2,
    )
    d.text(
        (x, 464),
        "и из этого рождается песня.",
        font=font("manrope.ttf", 25),
        fill=INK_2,
    )

    draw_player(img, (x, h - 138, photo_x + 150, h - 46))

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "пост-закреп-1200x675.png"
    img.save(path)
    logger.info("Картинка к посту: %s", path)
    return path

if __name__ == "__main__":
    build_cover()
    build_avatar()
    build_mobile_cover()
    build_pinned_post()
