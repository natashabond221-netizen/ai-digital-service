"""Поводы «Просто так» и «Свой повод» (Михаил, 06.10.2026).

Песню про человека без праздника выбрать было не из чего: «Что у тебя на
душе» — режим без людей, а любой праздник уходил в текст, и песня
поздравляла с тем, чего нет.
"""
from backend.agents.content.factory.clip_pipeline import build_card_text
from backend.agents.content.factory.song_prompts import build_song_prompt

JUST_BECAUSE = "❤️ Просто так — про близкого человека"
HERO = [{"name": "Тоня", "habits": "печёт пироги"}]


def test_just_because_song_is_dedication_not_congratulation():
    prompt = build_song_prompt({"event": JUST_BECAUSE, "heroes": HERO,
                                "genre": "поп"})

    assert "Повода нет" in prompt
    assert "не поздравляй" in prompt.lower()


def test_holiday_song_keeps_old_wording():
    prompt = build_song_prompt({"event": "🎂 День рождения", "heroes": HERO,
                                "genre": "поп"})

    assert "Повода нет" not in prompt


def test_own_occasion_goes_into_song_as_written():
    prompt = build_song_prompt({"event": "День пожилого человека",
                                "heroes": HERO, "genre": "поп"})

    assert "Событие: День пожилого человека" in prompt


def test_just_because_clip_card_says_for_you():
    """Финальная карточка: «Для тебя, Тоня!», а не «С праздником»."""
    assert build_card_text(JUST_BECAUSE, ["Тоня"]) == "Для тебя, Тоня!"
