"""HEIC с айфона принимается и уходит наружу пересохранённым в JPEG.

Прод 10.09.2026: Михаил снял героя на телефон и нажал «Создать клип» —
в логах «клип: фото отвергнуто — «IMG_5557.heic»: файл не изображение»,
задача не создавалась вовсе. HEIC/HEIF — формат съёмки айфона по
умолчанию, а Pillow без плагина его не открывает.
"""
from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from backend.core import image_validation as iv

_SAMPLE = Path(__file__).resolve().parent.parent / "docs" / "sales" / "IMG_1253.HEIC"


def test_heif_opener_registered() -> None:
    """Плагин подключён — иначе HEIC не откроется вовсе."""
    assert iv.HEIF_SUPPORTED


def test_heif_in_allowed_and_normalized() -> None:
    """HEIF разрешён на входе, но наружу уходит JPEG.

    Ни KIE, ни vision-модели HEIC не принимают, поэтому он в
    NORMALIZED_TO_JPEG рядом с MPO.
    """
    assert "HEIF" in iv.ALLOWED
    assert "HEIF" in iv.NORMALIZED_TO_JPEG


@pytest.mark.skipif(not _SAMPLE.exists(), reason="нет образца HEIC в репозитории")
def test_real_iphone_heic_becomes_jpeg() -> None:
    """Настоящий снимок айфона проходит проверку и конвертируется."""
    fmt, w, h, data = iv.validate_photo(
        _SAMPLE.read_bytes(), name="IMG_5557.heic", with_data=True)
    assert fmt == "JPEG"
    assert data[:3] == b"\xff\xd8\xff"          # JPEG-сигнатура
    assert w > iv.MIN_SIDE and h > iv.MIN_SIDE
    assert len(data) <= iv.MAX_BYTES            # влез в лимит после сжатия
    assert iv.EXT_BY_FORMAT[fmt] == ".jpg"      # ляжет на диск с верным именем


@pytest.mark.skipif(not _SAMPLE.exists(), reason="нет образца HEIC в репозитории")
def test_heic_stays_within_limit_after_conversion() -> None:
    """Конвертация не раздувает файл за MAX_BYTES.

    HEIC сжат плотнее JPEG: снимок 4284×5712 при quality=95 давал 7.0 МБ
    из 3.7. Кадр чуть крупнее перевалил бы за лимит уже ПОСЛЕ проверки
    размера — отказ на файле, который создал сам валидатор.
    """
    _, _, _, data = iv.validate_photo(_SAMPLE.read_bytes(), with_data=True)
    assert len(data) <= iv.MAX_BYTES


def test_jpeg_and_png_untouched() -> None:
    """Обычные форматы не задеты — это горячий путь всех загрузок."""
    for fmt, sig in (("JPEG", b"\xff\xd8\xff"), ("PNG", b"\x89PNG")):
        buf = io.BytesIO()
        Image.new("RGB", (400, 400), "gray").save(buf, format=fmt)
        got, w, h, data = iv.validate_photo(buf.getvalue(), with_data=True)
        assert got == fmt and (w, h) == (400, 400)
        assert data[:len(sig)] == sig


def test_rejection_message_mentions_heic() -> None:
    """Текст отказа называет HEIC среди годных форматов.

    Человек с айфона должен понимать, что его формат поддержан, а дело
    в чём-то другом.
    """
    with pytest.raises(iv.PhotoRejected) as e:
        iv.validate_photo(b"not an image at all")
    assert "не изображение" in str(e.value)

    buf = io.BytesIO()
    Image.new("RGB", (400, 400)).save(buf, format="TIFF")
    with pytest.raises(iv.PhotoRejected) as e:
        iv.validate_photo(buf.getvalue())
    assert "HEIC" in str(e.value)
