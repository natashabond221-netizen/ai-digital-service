"""Тесты схем Script/Beat/MusicBrief и промптов Сценариста."""
from backend.agents.content.factory.script_schemas import Beat, MusicBrief, Script


def test_beat_defaults():
    b = Beat(index=0, purpose="завязка", action="владелец тонет в заявках")
    assert b.who == []
    assert b.line is None
    assert b.sung_on_screen is False


def test_script_minimal_sales_reels():
    s = Script(
        mode="sales_reels", topic="напоминания клиентам",
        logline="AI освобождает мастера от рутины напоминаний",
        tone="тепло", message="освободи время — доверь рутину агенту",
        beats=[Beat(index=0, purpose="завязка", action="хаос заявок",
                    line="Опять забыл перезвонить...")],
        pain="теряет клиентов из-за забытых напоминаний",
    )
    assert s.aspect_ratio == "9:16"
    assert s.music_brief is None


def test_script_music_clip_with_brief():
    s = Script(
        mode="music_clip", topic="летний вайб", logline="город просыпается",
        tone="драйв", message="лови момент",
        beats=[Beat(index=0, purpose="припев", action="девушка поёт на крыше",
                    line="Солнце над городом", sung_on_screen=True)],
        music_brief=MusicBrief(suno_prompt="upbeat summer pop", lyrics="Солнце над городом",
                               structure="куплет-припев"),
        aspect_ratio="16:9",
    )
    assert s.music_brief.suno_prompt == "upbeat summer pop"
    assert s.beats[0].sung_on_screen is True
