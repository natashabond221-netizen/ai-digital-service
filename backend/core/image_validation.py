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


def validate_photo(data: bytes) -> tuple[str, int, int]:
    """Проверяет фото героя.

    Args:
        data: сырые байты загруженного файла.

    Returns:
        Кортеж (формат, ширина, высота).

    Raises:
        PhotoRejected: размер, формат или габариты не подходят.
    """
    if len(data) > MAX_BYTES:
        raise PhotoRejected("файл слишком большой (максимум 10 МБ)")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        img = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise PhotoRejected("файл не изображение") from exc

    fmt = (img.format or "").upper()
    if fmt not in ALLOWED:
        raise PhotoRejected("не изображение поддерживаемого формата "
                            "(нужен JPEG, PNG или WebP)")
    w, h = img.size
    if w > MAX_SIDE or h > MAX_SIDE:
        raise PhotoRejected("изображение слишком большое по размеру кадра")
    if w < MIN_SIDE or h < MIN_SIDE:
        raise PhotoRejected(f"изображение слишком маленькое "
                            f"(минимум {MIN_SIDE}×{MIN_SIDE})")
    return fmt, w, h
