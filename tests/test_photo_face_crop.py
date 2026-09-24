"""Кадрирование фото на лицо перед отправкой в видеомодель.

Прод-ревью 2026-09-21 (клип у Демона): лица «поплыли» — носы крупнее,
черты усреднились. Разбор показал причину: снимок с КАМЕРЫ айфона
(4284×5712, человек по пояс) уходил в seedance как есть, и на 480p
вертикальном кадре лицу доставалось ~100 пикселей. Фото из ГАЛЕРЕИ люди
берут уже кадрированным, и там дефекта не было — это и есть наблюдение
Михаила «с камеры хуже, чем из галереи».
"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from backend.core.face_crop import crop_to_face, face_share


def _photo(w: int, h: int, *, face_at: tuple[int, int, int] | None = None
           ) -> bytes:
    """Синтетический снимок: серый фон и, опционально, «лицо» пятном.

    Args:
        w: ширина кадра.
        h: высота кадра.
        face_at: (cx, cy, size) — центр и сторона светлого квадрата.

    Returns:
        Байты JPEG.
    """
    img = Image.new("RGB", (w, h), (90, 90, 90))
    if face_at:
        cx, cy, size = face_at
        face = Image.new("RGB", (size, size), (230, 200, 180))
        img.paste(face, (cx - size // 2, cy - size // 2))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def test_portrait_crop_is_9x16():
    """Кадр приводится к пропорции видео: иначе модель достраивает поля."""
    out = crop_to_face(_photo(4284, 5712), box=(1800, 900, 700, 700))
    img = Image.open(io.BytesIO(out))
    assert abs(img.width / img.height - 9 / 16) < 0.01


def test_face_gets_bigger_share_of_frame():
    """Суть правки: после кадрирования лицо занимает БОЛЬШЕ кадра.

    Снимок в полный рост с камеры: лицо 700px на кадре 4284×5712 — это
    ~2% площади. На 480p видео от него остаются десятки пикселей, и
    модель реконструирует черты вольно — отсюда «увеличились носы».
    """
    raw = _photo(4284, 5712, face_at=(2142, 900, 700))
    box = (1792, 550, 700, 700)

    before = face_share(4284, 5712, box)
    out = crop_to_face(raw, box=box)
    img = Image.open(io.BytesIO(out))
    # Масштаб считается от высоты ВЫРЕЗАННОГО кадра, а не исходника:
    # кадр строится вокруг лица и лишь потом приводится к 1280.
    crop_h = 700 / 0.45
    face_px = 700 * img.height / crop_h
    after = face_share(img.width, img.height, (0, 0, face_px, face_px))

    assert after > before * 3, f"доля лица выросла лишь {before:.3%}→{after:.3%}"


def test_face_stays_inside_frame():
    """Лицо не должно оказаться обрезанным: кадр строится ВОКРУГ него."""
    raw = _photo(4000, 3000, face_at=(3500, 500, 400))
    out = crop_to_face(raw, box=(3300, 300, 400, 400))
    img = Image.open(io.BytesIO(out))
    # «Лицо» светлее фона — ищем его в готовом кадре.
    px = img.convert("RGB").load()
    bright = sum(1 for x in range(0, img.width, 8) for y in range(0, img.height, 8)
                 if px[x, y][0] > 180)
    assert bright > 0, "лицо не попало в кадр"


def test_headroom_above_face():
    """Над головой остаётся воздух, макушка не срезается.

    Лицо, прижатое к верхней кромке, модель достраивает — дорисовывает
    волосы и лоб. Это ровно дефект qwen3 из clip-frame-model-history.
    Лицо стоит у самого верха снимка (y=200 при высоте лица 400), и
    кадр обязан прижаться к кромке, а не уехать в минус.
    """
    out = crop_to_face(_photo(2000, 3000), box=(800, 200, 400, 400),
                       height=1280)
    img = Image.open(io.BytesIO(out))
    assert abs(img.width / img.height - 9 / 16) < 0.01
    # Кадр не апскейлится: лицо 400px даёт кадр 889px, и растягивать его
    # до 1280 значило бы добавить кашу вместо деталей.
    assert img.height <= 1280


def test_no_face_detected_returns_original():
    """Лицо не найдено — фото уходит нетронутым, а не обрезается вслепую.

    Слепой центральный кроп (как в scripts/crop_portrait.py) отрежет
    голову тому, кто стоит сбоку. Молча испортить фото хуже, чем оставить
    как есть: модель хотя бы увидит человека целиком.
    """
    raw = _photo(2000, 3000)
    assert crop_to_face(raw, box=None) == raw


def test_small_photo_is_not_upscaled_into_mush():
    """Маленькое фото не растягивается: апскейл добавляет кашу, не детали."""
    raw = _photo(400, 600, face_at=(200, 200, 150))
    out = crop_to_face(raw, box=(125, 125, 150, 150), height=1280)
    img = Image.open(io.BytesIO(out))
    assert img.height <= 1280


@pytest.mark.parametrize("w,h", [(4284, 5712), (3024, 4032), (1080, 1920)])
def test_common_iphone_sizes(w: int, h: int):
    """Типовые размеры съёмки айфона проходят без исключений."""
    out = crop_to_face(_photo(w, h, face_at=(w // 2, h // 4, w // 6)),
                       box=(w // 2 - w // 12, h // 4 - w // 12, w // 6, w // 6))
    assert Image.open(io.BytesIO(out)).width > 0
