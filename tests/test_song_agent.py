import asyncio
from unittest.mock import AsyncMock

from backend.agents.content.factory.song_prompts import build_song_prompt
from backend.agents.content.factory.song_agent import song_lyrics_node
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


def test_song_lyrics_node_returns_lyrics():
    fake_router = AsyncMock()
    fake_router.acomplete = AsyncMock(return_value="[verse] Анна\n[chorus] с днём рождения")
    payload = {"event": "день рождения", "heroes": [{"name": "Анна", "bio": "горы"}],
               "guests": [], "theme": "счастья", "genre": "pop"}
    out = asyncio.run(song_lyrics_node(payload, router=fake_router))
    assert "lyrics" in out and "[chorus]" in out["lyrics"]
