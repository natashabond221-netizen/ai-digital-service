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


def test_reject_names_the_actual_format():
    """Отказ называет РАСПОЗНАННЫЙ формат.

    Прод 2026-08-05: пользователь грузит три файла с расширением .jpeg,
    получает «нужен JPEG, PNG или WebP» — и не знает ни какой из файлов
    виноват, ни чем он на самом деле является. Разбор занял всю сессию.
    """
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="GIF")

    with pytest.raises(PhotoRejected, match="GIF"):
        validate_photo(buf.getvalue())


def test_reject_names_the_file():
    """Имя файла в тексте отказа — видно, КАКОЕ из трёх фото не прошло."""
    with pytest.raises(PhotoRejected, match="IMG_0423.jpeg"):
        validate_photo(b"MZ\x90\x00" + b"\x00" * 2048, name="IMG_0423.jpeg")
