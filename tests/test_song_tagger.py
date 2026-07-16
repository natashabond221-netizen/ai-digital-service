import asyncio
from unittest.mock import AsyncMock

from backend.agents.content.factory.song_tagger import (
    build_tagger_prompt, song_tagger_node,
)


def test_tagger_prompt_includes_genre_and_lyrics_and_structural_tags():
    p = build_tagger_prompt("Анна, с днём рождения", genre="club")
    assert "club" in p                       # жанр как подсказка ГДЕ теги
    assert "Анна, с днём рождения" in p       # исходный текст в промпте
    assert "[chorus]" in p or "[verse]" in p  # инструкция про структурные теги
    # теггер НЕ дублирует стилевые дескрипторы GENRE_STYLES (только структура)
    assert "vocals" not in p.lower()


def test_song_tagger_node_returns_tagged():
    fake = AsyncMock()
    fake.acomplete = AsyncMock(return_value="[verse] Анна\n[chorus] с днём рождения")
    out = asyncio.run(song_tagger_node("Анна\nс днём рождения", genre="pop", router=fake))
    assert "tagged_lyrics" in out and "[chorus]" in out["tagged_lyrics"]
