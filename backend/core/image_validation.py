"""Проверка фото героя перед отправкой в генерацию.

Тип определяется по содержимому файла, не по расширению и не по
заголовку Content-Type: оба задаются клиентом и подделываются.
"""
from __future__ import annotations

import io

from PIL import Image

# HEIC/HEIF — формат съёмки айфона по умолчанию, и Pillow без плагина его не
# открывает вовсе. Прод 10.09.2026: «IMG_5557.heic: файл не изображение» —
# клип не запускался, человек снял на телефон и упёрся в отказ. Регистрация
# глобальная и одноразовая, как того требует pillow-heif.
try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:  # pragma: no cover — окружение без плагина
    HEIF_SUPPORTED = False

MAX_BYTES = 10 * 1024 * 1024
MIN_SIDE = 256
MAX_SIDE = 8192
ALLOWED = {"JPEG", "PNG", "WEBP", "MPO", "HEIF"}
# MPO — контейнер из нескольких JPEG-кадров: так айфон сохраняет HDR и
# портретный режим. Снимок нормальный, отказывать на нём нельзя, но наружу
# он уходить не должен: первый кадр пересохраняется в обычный JPEG.
#
# HEIF — та же история: снимок хороший, но ни KIE, ни vision-модели его не
# принимают, поэтому наружу он тоже уходит пересохранённым в JPEG.
NORMALIZED_TO_JPEG = {"MPO", "HEIF"}
# Расширение по распознанному формату: имя файла от клиента не используется,
# а без расширения файловый хост не понимает тип содержимого.
EXT_BY_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class PhotoRejected(ValueError):
    """Фото не принято: причина в тексте исключения (показывается пользователю)."""


def validate_photo(data: bytes, *, name: str = "",
                   with_data: bool = False) -> tuple:
    """Проверяет фото героя.

    Args:
        data: сырые байты загруженного файла.
        name: имя файла от клиента — только для текста отказа. В путь оно
            не попадает: имя задаётся вызывающим по распознанному формату.
        with_data: вернуть ещё и байты для записи на диск. У MPO они
            отличаются от входных (пересохранённый первый кадр), у
            остальных форматов это тот же объект.

    Returns:
        Кортеж (формат, ширина, высота), а при with_data — плюс байты.
        Формат уже нормализован: для MPO возвращается JPEG.

    Raises:
        PhotoRejected: размер, формат или габариты не подходят.
    """
    # Имя в тексте отказа: фото несколько (герой, гости, совместное), и без
    # него не видно, КАКОЕ не прошло. Прод 2026-08-05 — разбор занял сессию.
    at = f"«{name}»: " if name else ""
    if len(data) > MAX_BYTES:
        raise PhotoRejected(f"{at}файл слишком большой (максимум 10 МБ)")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise PhotoRejected(f"{at}файл не изображение") from exc

    fmt = (img.format or "").upper()
    if fmt not in ALLOWED:
        # Формат называется прямо: расширение врёт (айфон отдаёт HEIC под
        # именем .jpeg), и без распознанного типа причина неочевидна.
        raise PhotoRejected(f"{at}формат {fmt or 'неизвестный'} не подходит "
                            f"(нужен JPEG, PNG, WebP или HEIC с айфона)")
    w, h = img.size
    if w > MAX_SIDE or h > MAX_SIDE:
        raise PhotoRejected(f"{at}изображение слишком большое по размеру кадра")
    if w < MIN_SIDE or h < MIN_SIDE:
        raise PhotoRejected(f"{at}изображение слишком маленькое "
                            f"(минимум {MIN_SIDE}×{MIN_SIDE}, у файла "
                            f"{w}×{h})")

    if fmt in NORMALIZED_TO_JPEG:
        # Пересохраняем ПОСЛЕ проверок: негодное фото не тратит на себя
        # лишнюю работу. Берётся первый кадр (сам снимок), довесок HDR
        # отбрасывается — что с ним сделают nano-banana-2 и Grok, не
        # проверено, а живая проба платная.
        try:
            img.seek(0)
            rgb = img.convert("RGB")
            # Качество подбирается, а не назначается: HEIC сжат заметно
            # плотнее JPEG, и снимок айфона 4284×5712 при quality=95
            # раздувался с 3.9 МБ до 7.0 — кадр чуть крупнее перевалил бы
            # за MAX_BYTES уже ПОСЛЕ проверки размера, и отказ пришёл бы
            # на файл, который сам же и создал валидатор.
            for quality in (95, 88, 82):
                out = io.BytesIO()
                rgb.save(out, format="JPEG", quality=quality, optimize=True)
                if out.tell() <= MAX_BYTES:
                    break
        except Exception as exc:
            raise PhotoRejected(f"{at}не удалось прочитать снимок "
                                f"из контейнера {fmt}") from exc
        data = out.getvalue()
        if len(data) > MAX_BYTES:
            raise PhotoRejected(f"{at}снимок слишком тяжёлый даже после "
                                f"сжатия — уменьшите разрешение")
        fmt = "JPEG"

    return (fmt, w, h, data) if with_data else (fmt, w, h)
