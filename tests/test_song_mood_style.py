"""Настроение доезжает не только до текста песни, но и до СТИЛЯ трека.

Прод-ревью 10.09.2026: в промпт текста настроение уходило («Тон песни —
весёлая»), а style для Suno собирался из одного жанра. Рэп со style
«hip-hop, boom bap, rhythmic» звучал одинаково жёстко при любой кнопке:
слова весёлые, музыка нет. Михаил: «жанр рэп, как-то звучит всё равно
грустновато».
"""
from __future__ import annotations

import pytest

from backend.agents.content.factory import media_config as cfg


@pytest.mark.parametrize("mood,expected", [
    ("весёлая", "upbeat, joyful, playful"),
    ("душевная", "warm, heartfelt, sincere"),
    ("юмористическая", "playful, tongue-in-cheek, lighthearted"),
    ("трогательная", "tender, emotional, moving"),
    ("грустная", "melancholic, wistful, slow"),
])
def test_tiles_mood_maps_to_style(mood: str, expected: str) -> None:
    """Каждая кнопка MoodTiles даёт свой style-тег."""
    assert cfg.mood_style_tag(mood) == expected


@pytest.mark.parametrize("mood", [
    "Веселое",              # ветка «что на душе»: свободный текст, другой род
    "радостное, лёгкое",    # плейсхолдер FeelingScreen
    "ВЕСЁЛАЯ",              # регистр
    " весёлая ",            # пробелы
])
def test_free_text_mood_recognised(mood: str) -> None:
    """Свободный текст распознаётся по корню, а не только точным совпадением.

    В ветке «что у тебя на душе» настроение пишут руками — точный ключ
    там не совпадёт никогда.
    """
    assert cfg.mood_style_tag(mood) == "upbeat, joyful, playful"


@pytest.mark.parametrize("mood", ["", "   ", None, "зелёный", "12345"])
def test_unknown_mood_leaves_genre_style(mood) -> None:
    """Нераспознанное настроение не портит стиль: остаётся чистый жанр."""
    assert cfg.mood_style_tag(mood) == ""


def test_yo_is_not_required() -> None:
    """«е» вместо «ё» — то же настроение: люди пишут без ё."""
    assert cfg.mood_style_tag("веселая") == cfg.mood_style_tag("весёлая")


def test_first_named_mood_wins() -> None:
    """При двух настроениях в строке выигрывает названное первым."""
    assert cfg.mood_style_tag("грустная, но душевная") == "melancholic, wistful, slow"


def test_every_tile_word_covered() -> None:
    """Ни одна кнопка фронта не осталась без тега.

    Регресс на рассинхрон: добавили плитку в MoodTiles.tsx и забыли тег —
    песня молча вернулась бы к жанровому звучанию.
    """
    for word in cfg.MOOD_STYLE_BY_WORD:
        assert cfg.mood_style_tag(word), f"нет тега для «{word}»"
