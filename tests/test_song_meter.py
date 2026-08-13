"""Тесты метрики песни: счётчик слогов и жанровые каркасы."""
from backend.agents.content.factory.song_meter import (
    METER_FALLBACK, METERS, count_syllables, meter_for, off_meter_lines,
    scan_lyrics,
)


# --- Счётчик слогов: в русском слог = гласная ---


def test_count_syllables_counts_vowels():
    assert count_syllables("Четырнадцать лет") == 5


def test_count_syllables_ignores_punctuation_and_dashes():
    # Тире и знаки не слоги: «Ты — ангел мой» = ты-ан-гел-мой.
    assert count_syllables("Ты — ангел мой,") == 4


def test_count_syllables_counts_yo_and_uppercase():
    assert count_syllables("НАДЁЖЕН") == 3


def test_count_syllables_empty_line():
    assert count_syllables("") == 0
    assert count_syllables("—  ,  !") == 0


def test_count_syllables_ignores_latin():
    # Латиница не считается: там гласная ≠ слог (немая «e» в Love, «y» в Story).
    # Строка с англицизмом просто выйдет чуть короче — это осознанный компромисс.
    assert count_syllables("Love Story") == 0
    assert count_syllables("Наша Love Story") == 2


# --- Жанровые каркасы ---


def test_meter_for_known_genre():
    m = meter_for("chanson")
    assert m.verse_syllables > 0 and m.chorus_syllables > 0
    assert m.verse_lines > 0 and m.rhyme_verse


def test_meter_chorus_differs_from_verse():
    # Контраст куплет/припев — то, что даёт песне подъём. Совпадение размеров
    # даёт монотонный «идеальный квадрат», от которого мы и уходим.
    for genre in METERS:
        m = METERS[genre]
        assert m.chorus_syllables != m.verse_syllables, genre


def test_meter_for_unknown_genre_falls_back():
    assert meter_for("не-жанр") is METER_FALLBACK
    assert meter_for("") is METER_FALLBACK
    assert meter_for(None) is METER_FALLBACK


def test_meters_cover_all_genre_styles():
    # Каждый жанр UI обязан иметь каркас, иначе тихий фолбэк в дефолт.
    from backend.agents.content.factory import media_config as mc
    for genre in mc.GENRE_STYLES:
        assert genre in METERS, genre


def test_rap_is_denser_than_ballad():
    # Рэп плотнее по слогам на строку, чем шансон-баллада.
    assert METERS["rap"].verse_syllables > METERS["chanson"].verse_syllables


# --- Замер готового текста ---


def test_scan_lyrics_reports_lines_with_counts():
    scan = scan_lyrics("Четырнадцать лет\n\nТы — ангел мой,")
    assert scan == [("Четырнадцать лет", 5), ("Ты — ангел мой,", 4)]


def test_scan_lyrics_skips_structural_tags():
    scan = scan_lyrics("[verse]\nКуплет 1:\nГород мой любимый")
    assert [line for line, _ in scan] == ["Город мой любимый"]


def test_off_meter_lines_flags_outliers():
    # Допуск ±1 слог: 11 и 12 в норме при цели 11, 8 — выбивается.
    lines = [("ровно одиннадцать слогов тут", 11), ("почти", 12), ("коротко", 8)]
    bad = off_meter_lines(lines, target=11, tolerance=1)
    assert bad == [("коротко", 8)]


def test_off_meter_lines_empty_when_all_fit():
    assert off_meter_lines([("а", 11), ("б", 10)], target=11, tolerance=1) == []
