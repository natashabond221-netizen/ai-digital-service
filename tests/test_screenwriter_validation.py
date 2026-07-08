"""Тесты детерминированного валидатора Script."""
from backend.agents.content.factory.script_schemas import Beat, MusicBrief, Script
from backend.agents.content.factory.script_validation import validate_script


def _beats(n):
    return [Beat(index=i, purpose="p", action="a") for i in range(n)]


def test_valid_sales_reels_passes():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3), pain="боль есть")
    assert validate_script(s) == []


def test_too_few_beats_fails():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(2), pain="боль")
    assert any("бит" in e for e in validate_script(s))


def test_bad_indices_fail():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w", message="m",
               pain="боль",
               beats=[Beat(index=0, purpose="p", action="a"),
                      Beat(index=5, purpose="p", action="a"),
                      Beat(index=2, purpose="p", action="a")])
    assert any("index" in e for e in validate_script(s))


def test_sales_reels_without_pain_fails():
    s = Script(mode="sales_reels", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("pain" in e or "боль" in e for e in validate_script(s))


def test_music_clip_without_music_brief_fails():
    s = Script(mode="music_clip", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("music_brief" in e for e in validate_script(s))


def test_music_clip_singing_beat_without_line_fails():
    s = Script(mode="music_clip", topic="t", logline="l", tone="w", message="m",
               music_brief=MusicBrief(suno_prompt="pop", structure="куплет"),
               beats=[Beat(index=0, purpose="p", action="a"),
                      Beat(index=1, purpose="p", action="a"),
                      Beat(index=2, purpose="p", action="поёт", sung_on_screen=True)])
    assert any("line" in e or "лирик" in e for e in validate_script(s))


def test_unknown_mode_fails():
    s = Script(mode="tiktok", topic="t", logline="l", tone="w",
               message="m", beats=_beats(3))
    assert any("режим" in e for e in validate_script(s))
