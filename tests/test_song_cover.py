"""Обложка песни для дистрибуции: промпт, постобработка, наложение текста.

Проверки из задания (`docs/design/task-cover-generator.md`, раздел «Как
проверить») — все без единого платного вызова: генерация подменяется, а
постобработка работает на картинках, нарисованных Pillow прямо здесь.
"""
from __future__ import annotations

import io

import pytest
from PIL import Image

from backend.agents.content.factory import song_cover as sc


# ── промпт ──────────────────────────────────────────────────────────────

def test_prompt_bans_are_last_line():
    """Запреты стоят ПОСЛЕДНЕЙ строкой — мягкие формулировки модель игнорирует.

    Та же грабля, что у сборщика кадра клипа: запрет текста, поднятый в
    середину промпта, был пойман надписью в кадре (проба 20.07).
    """
    prompt = sc.build_cover_prompt(event="день рождения", mood="весёлая",
                                   genre="pop", theme="про маму")
    assert prompt.rstrip().endswith(sc.COVER_BANS)


def test_prompt_bans_forbid_text_faces_and_logos():
    """В запретах названы буквы, лица и логотипы — прямые отказы площадок."""
    for ban in ("no text", "no letters", "no words", "no faces",
                "no watermark", "no logo"):
        assert ban in sc.COVER_BANS


def test_prompt_carries_song_data():
    """Настроение песни доезжает до промпта: обложка про эту песню, не вообще."""
    prompt = sc.build_cover_prompt(event="годовщина", mood="трогательная",
                                   genre="chanson", theme="про море")
    assert "годовщина" in prompt
    assert "трогательная" in prompt
    assert "про море" in prompt


def test_prompt_survives_empty_draft():
    """Пустой черновик не даёт пустого промпта и не роняет сборку.

    В ветке «что у тебя на душе» повода и темы может не быть вовсе.
    """
    prompt = sc.build_cover_prompt(event="", mood="", genre="", theme="")
    assert prompt.strip()
    assert prompt.rstrip().endswith(sc.COVER_BANS)


def test_prompt_asks_square():
    """Обложка строго квадратная — пропорция уходит и в промпт, и в input."""
    assert sc.COVER_INPUT_EXTRA["aspect_ratio"] == "1:1"


# ── постобработка ───────────────────────────────────────────────────────

def _png(size: tuple[int, int], mode: str = "RGB") -> bytes:
    """Рисует картинку заданных габаритов и режима (вход постобработки)."""
    img = Image.new(mode, size, "navy")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_postprocess_returns_exact_square(tmp_path):
    """Отдаёт РОВНО квадрат стороны COVER_SIDE, обрезкой по центру."""
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(dest))
    with Image.open(dest) as img:
        assert img.size == (sc.COVER_SIDE, sc.COVER_SIDE)


def test_postprocess_crops_not_stretches(tmp_path):
    """Неквадратный вход обрезается по центру, а не растягивается.

    Растяжение площадки ловят по искажённым пропорциям; проверяем, что
    взята середина кадра, — по цвету центральной полосы.
    """
    # Короткая сторона заведомо больше целевой: иначе сработает запрет
    # апскейла и проверять пришлось бы уже не обрезку.
    img = Image.new("RGB", (3600, 1800), "black")
    # Центральный квадрат 1800×1800 красим целиком: после обрезки по центру
    # картинка обязана стать красной, при растяжении в неё попадёт чёрное.
    img.paste(Image.new("RGB", (1800, 1800), "red"), (900, 0))
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(buf.getvalue(), str(dest))
    with Image.open(dest) as out:
        assert out.size == (sc.COVER_SIDE, sc.COVER_SIDE)
        r, g, b = out.convert("RGB").getpixel((10, sc.COVER_SIDE // 2))
        assert r > 200 and g < 60 and b < 60, "взят не центр кадра"


def test_postprocess_is_rgb_jpeg(tmp_path):
    """JPG и RGB — PNG/TIFF и CMYK часть дистрибьюторов отклоняет."""
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(dest))
    with Image.open(dest) as img:
        assert img.format == "JPEG"
        assert img.mode == "RGB"


def test_postprocess_accepts_rgba(tmp_path):
    """RGBA-вход не роняет сохранение: в JPEG альфа-канала нет.

    Модель отдаёт PNG, и он вполне может прийти с альфой — без конвертации
    Pillow бросил бы «cannot write mode RGBA as JPEG».
    """
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536), mode="RGBA"), str(dest))
    with Image.open(dest) as img:
        assert img.mode == "RGB"


def test_postprocess_sets_dpi(tmp_path):
    """DPI 72 — требование площадок."""
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(dest))
    with Image.open(dest) as img:
        assert tuple(round(x) for x in img.info.get("dpi", (0, 0))) == (72, 72)


def test_postprocess_never_upscales(tmp_path):
    """Выдачу МЕНЬШЕ целевой стороны не растягиваем — правила ловят апскейл.

    Вместо тихого растягивания отдаём честный размер: сторона равна тому,
    что реально пришло от модели.
    """
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((900, 900)), str(dest))
    with Image.open(dest) as img:
        assert img.size == (900, 900), "маленькую выдачу апскейлить нельзя"


def test_postprocess_downscales_oversize(tmp_path):
    """Выдачу БОЛЬШЕ целевой уменьшаем до стороны — это не апскейл."""
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((4000, 4000)), str(dest))
    with Image.open(dest) as img:
        assert img.size == (sc.COVER_SIDE, sc.COVER_SIDE)


# ── текст ───────────────────────────────────────────────────────────────

def test_text_is_off_by_default(tmp_path):
    """По умолчанию обложка чистая: правила текста не требуют.

    Пиксельно: без надписи картинка остаётся однотонной.
    """
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(dest))
    with Image.open(dest) as img:
        colors = img.convert("RGB").getcolors(maxcolors=1 << 20)
    assert colors is not None and len(colors) < 20, "на чистой обложке надпись"


def test_text_overlay_changes_image(tmp_path):
    """Заказанный текст реально ложится на картинку."""
    plain = tmp_path / "plain.jpg"
    titled = tmp_path / "titled.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(plain))
    sc.postprocess_cover(_png((1536, 1536)), str(titled),
                         title="Мама", artist="Сергей")
    assert plain.read_bytes() != titled.read_bytes()


def test_text_is_verbatim(tmp_path):
    """Текст накладывается СЛОВО В СЛОВО — сокращения означают отказ релиза.

    Проверяем, что модуль не правит строку: правила площадок требуют
    точного совпадения с названием релиза.
    """
    assert sc.cover_text_lines("  Мама  ", "  Сергей Петров  ") == [
        "Мама", "Сергей Петров"]


def test_text_skips_empty_parts():
    """Пустое имя артиста не даёт пустой строки на обложке."""
    assert sc.cover_text_lines("Мама", "") == ["Мама"]
    assert sc.cover_text_lines("", "") == []


def test_text_overlay_survives_missing_font(tmp_path, monkeypatch):
    """Нет шрифта — обложка всё равно сохраняется, но БЕЗ текста.

    Молча выдать картинку с кривым дефолтным шрифтом нельзя: кириллица
    выйдет квадратами, и релиз отклонят. Лучше честная чистая обложка.
    """
    monkeypatch.setattr(sc, "FONT_CANDIDATES", ())
    dest = tmp_path / "cover.jpg"
    sc.postprocess_cover(_png((1536, 1536)), str(dest),
                         title="Мама", artist="Сергей")
    with Image.open(dest) as img:
        assert img.size == (sc.COVER_SIDE, sc.COVER_SIDE)


# ── цена ────────────────────────────────────────────────────────────────

def test_cost_is_shown_before_spending():
    """Цена известна ДО генерации — человек видит трату заранее."""
    assert sc.COVER_COST_CREDITS > 0
