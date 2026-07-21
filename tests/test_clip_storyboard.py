"""Текст песни → Script для Режиссёра. LLM не вызывается."""
from backend.agents.content.factory.clip_pipeline import song_to_script

LYRICS = """[verse]
Дед выходил на рассвете к реке
Лодка качалась на серой воде

[chorus]
Годы летели быстрее чем дым
Ты для нас навсегда молодым
"""


def test_beats_follow_lyric_lines():
    """Каждая строка песни даёт бит — картинка совпадает со словами."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей")
    lines = [b.line for b in sc.beats]
    assert "Дед выходил на рассвете к реке" in lines
    assert "Ты для нас навсегда молодым" in lines
    assert sc.aspect_ratio == "9:16"
    assert sc.mode == "music_clip"


def test_service_markers_dropped():
    """Разметка Suno [verse]/[chorus] в кадр не попадает."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей")
    assert all("[" not in (b.line or "") for b in sc.beats)


def test_limit_for_debug_mode():
    """Отладочный режим: 2 сцены вместо всех — прогон за копейки."""
    sc = song_to_script(LYRICS, title="Деду", event="юбилей", limit=2)
    assert len(sc.beats) == 2


def test_empty_lyrics_raises():
    import pytest
    with pytest.raises(ValueError, match="пустой текст"):
        song_to_script("   ", title="x", event="y")


def test_duration_matches_scene_count():
    sc = song_to_script(LYRICS, title="Деду", event="юбилей", scene_sec=6)
    assert sc.target_duration_sec == len(sc.beats) * 6
