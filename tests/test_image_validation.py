"""Тесты приёма фото героя: тип по содержимому, размер, габариты."""
import io

import pytest
from PIL import Image

from backend.core.image_validation import PhotoRejected, validate_photo


def _png(w: int = 512, h: int = 512) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (120, 90, 60)).save(buf, format="PNG")
    return buf.getvalue()


def _mpo(w: int = 724, h: int = 1086) -> bytes:
    """Двухкадровый MPO — так айфон отдаёт HDR и портретный режим.

    Кадры разного цвета: по цвету пикселя видно, какой из них дошёл до
    результата (первый — «настоящий» снимок, второй — довесок).
    """
    buf = io.BytesIO()
    first = Image.new("RGB", (w, h), (200, 60, 60))
    second = Image.new("RGB", (w, h), (60, 60, 200))
    first.save(buf, format="MPO", append_images=[second])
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


def test_mpo_accepted_as_jpeg():
    """MPO с айфона принимается и отдаётся наружу как обычный JPEG.

    Прод 2026-08-13: «Сделать клип» падал с 400 на `IMG_0423.jpeg` —
    Pillow распознавал айфоновский HDR-снимок как MPO (контейнер из
    нескольких JPEG-кадров), а в ALLOWED его не было. Файл при этом
    нормальный: отказывать пользователю на массовом формате нельзя.
    """
    fmt, w, h = validate_photo(_mpo())

    assert fmt == "JPEG", "наружу MPO уходить не должен — только JPEG"
    assert (w, h) == (724, 1086)


def test_mpo_data_is_rewritten_to_single_frame():
    """Байты пересохраняются: на выходе один кадр, а не контейнер.

    Второй кадр не должен уехать в nano-banana-2 и Grok — как модели
    поведут себя с MPO, не проверено, а проверка платная.
    """
    _, _, _, data = validate_photo(_mpo(), with_data=True)

    out = Image.open(io.BytesIO(data))
    assert out.format == "JPEG"
    assert getattr(out, "n_frames", 1) == 1
    # Красный — первый кадр; синий означал бы, что взят довесок.
    r, g, b = out.convert("RGB").getpixel((10, 10))
    assert r > 150 and b < 100


def test_plain_jpeg_bytes_untouched():
    """Обычный JPEG не пересохраняется — лишней потери качества нет."""
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    src = buf.getvalue()

    fmt, _, _, data = validate_photo(src, with_data=True)

    assert fmt == "JPEG"
    assert data is src
