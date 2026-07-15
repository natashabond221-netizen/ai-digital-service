from backend.agents.content.factory.song_prompts import build_song_prompt
from backend.agents.content.factory import media_config as mc


def test_genre_styles_cover_all_genres():
    for g in ("club", "rap", "rnb", "rock", "pop", "chanson"):
        assert g in mc.GENRE_STYLES and mc.GENRE_STYLES[g]


def test_build_song_prompt_includes_hero_bio_and_tag_instruction():
    payload = {
        "event": "день рождения",
        "heroes": [{"name": "Анна", "surname": "", "bio": "любит горы и кофе"}],
        "guests": [{"name": "Пётр"}],
        "theme": "пожелать счастья",
        "genre": "pop",
    }
    prompt = build_song_prompt(payload)
    assert "Анна" in prompt
    assert "любит горы и кофе" in prompt          # био доходит до промпта
    assert "день рождения" in prompt
    assert "[chorus]" in prompt or "теги" in prompt.lower()  # инструкция про теги усиления
