"""Фото уменьшается перед vision-вызовом.

Прод 11.09.2026: снимок с айфона 4284×5712 после конвертации весил 7 МБ,
в base64 — 9.4 МБ текста. Anthropic держит предел около 5 МБ на картинку,
и запрос не укладывался в 30-секундный таймаут роутера. Хуже того: висящий
вызов держал воркер, и у Михаила переставала отвечать ГЕНЕРАЦИЯ ТЕКСТА
песни — «Не удалось сгенерировать текст» на экране, где фото ни при чём.
"""
from __future__ import annotations

import base64
import io
from pathlib import Path

import pytest
from PIL import Image

from backend.agents.content.factory import photo_portrait as pp

_HEIC = Path(__file__).resolve().parent.parent / "docs" / "sales" / "IMG_1253.HEIC"
# Предел провайдера ~5 МБ на изображение; держим запас, кадр лица столько
# не требует.
_SANE_B64_BYTES = 1024 * 1024


def _decoded(b64: str) -> Image.Image:
    return Image.open(io.BytesIO(base64.b64decode(b64)))


def test_big_photo_is_downscaled(tmp_path: Path) -> None:
    """Кадр больше потолка ужимается по длинной стороне."""
    big = tmp_path / "big.jpg"
    Image.new("RGB", (4284, 5712), "gray").save(big, quality=95)

    img = _decoded(pp._photo_b64(str(big)))
    assert max(img.size) == pp.VISION_MAX_SIDE
    assert img.size == (1152, 1536)          # пропорции сохранены


def test_small_photo_not_upscaled(tmp_path: Path) -> None:
    """Маленькое фото не растягивается — лишние пиксели ничего не добавят."""
    small = tmp_path / "small.jpg"
    Image.new("RGB", (640, 480), "gray").save(small)

    assert _decoded(pp._photo_b64(str(small))).size == (640, 480)


def test_payload_fits_provider_limit(tmp_path: Path) -> None:
    """base64 укладывается в разумный размер запроса."""
    big = tmp_path / "big.png"
    Image.new("RGB", (4000, 3000), "gray").save(big)

    assert len(pp._photo_b64(str(big))) < _SANE_B64_BYTES


def test_output_is_jpeg(tmp_path: Path) -> None:
    """Наружу всегда JPEG — media_type роутера считается по байтам."""
    png = tmp_path / "a.png"
    Image.new("RGB", (2000, 2000), "gray").save(png)

    assert base64.b64decode(pp._photo_b64(str(png)))[:3] == b"\xff\xd8\xff"


@pytest.mark.skipif(not _HEIC.exists(), reason="нет образца HEIC")
def test_iphone_heic_readable_here(tmp_path: Path) -> None:
    """HEIC открывается и в этом модуле, а не только в валидаторе.

    Плагин Pillow регистрируется глобально, но только при импорте
    image_validation — без него портрет падал бы на фото, загрузку
    которого валидатор уже одобрил.
    """
    b64 = pp._photo_b64(str(_HEIC))
    assert max(_decoded(b64).size) == pp.VISION_MAX_SIDE
    assert len(b64) < _SANE_B64_BYTES
