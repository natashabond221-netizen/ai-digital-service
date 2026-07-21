"""Тесты приёма фото героя: тип по содержимому, размер, габариты."""
import io

import pytest
from PIL import Image

from backend.core.image_validation import PhotoRejected, validate_photo


def _png(w: int = 512, h: int = 512) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 90, 60)).save(buf, format="PNG")
    return buf.getvalue()


def test_valid_png_accepted():
    fmt, w, h = validate_photo(_png())
    assert fmt == "PNG"
    assert (w, h) == (512, 512)


def test_disguised_executable_rejected():
    """Файл с расширением .jpg, но не картинка — отвергается."""
    with pytest.raises(PhotoRejected, match="не изображение"):
        validate_photo(b"MZ\x90\x00" + b"\x00" * 2048)


def test_oversize_rejected():
    """Больше 10 МБ — отказ до всякой распаковки."""
    with pytest.raises(PhotoRejected, match="слишком большой"):
        validate_photo(b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * 1024 * 1024 + 1))


def test_too_small_rejected():
    """KIE требует минимум 256x256."""
    with pytest.raises(PhotoRejected, match="слишком маленькое"):
        validate_photo(_png(100, 100))


def test_decompression_bomb_rejected():
    """Огромные габариты при малом весе — отказ, а не попытка распаковки."""
    buf = io.BytesIO()
    Image.new("RGB", (20000, 20000), (0, 0, 0)).save(buf, format="PNG")
    with pytest.raises(PhotoRejected):
        validate_photo(buf.getvalue())
