"""Проверка фото героя перед отправкой в генерацию.

Тип определяется по содержимому файла, не по расширению и не по
заголовку Content-Type: оба задаются клиентом и подделываются.
"""
from __future__ import annotations

import io

from PIL import Image

MAX_BYTES = 10 * 1024 * 1024
MIN_SIDE = 256
MAX_SIDE = 8192
ALLOWED = {"JPEG", "PNG", "WEBP"}
# Расширение по распознанному формату: имя файла от клиента не используется,
# а без расширения файловый хост не понимает тип содержимого.
EXT_BY_FORMAT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


class PhotoRejected(ValueError):
    """Фото не принято: причина в тексте исключения (показывается пользователю)."""


def validate_photo(data: bytes, *, name: str = "") -> tuple[str, int, int]:
    """Проверяет фото героя.

    Args:
        data: сырые байты загруженного файла.
        name: имя файла от клиента — только для текста отказа. В путь оно
            не попадает: имя задаётся вызывающим по распознанному формату.

    Returns:
        Кортеж (формат, ширина, высота).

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
                            f"(нужен JPEG, PNG или WebP)")
    w, h = img.size
    if w > MAX_SIDE or h > MAX_SIDE:
        raise PhotoRejected(f"{at}изображение слишком большое по размеру кадра")
    if w < MIN_SIDE or h < MIN_SIDE:
        raise PhotoRejected(f"{at}изображение слишком маленькое "
                            f"(минимум {MIN_SIDE}×{MIN_SIDE}, у файла "
                            f"{w}×{h})")
    return fmt, w, h
