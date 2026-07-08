"""Тесты music_clip: сегментация трека, sung_on_screen в Scene, ветка видео."""
from backend.agents.content.factory.assembler import build_segment_cmd


def test_segment_cmd_has_ss_and_t():
    cmd = build_segment_cmd("track.mp3", 4.0, 2.5, "seg.mp3")
    joined = " ".join(map(str, cmd))
    assert "-ss" in cmd and "4.0" in joined
    assert "-t" in cmd and "2.5" in joined
    assert cmd[-1] == "seg.mp3"


def test_scene_has_sung_on_screen_default_false():
    from backend.agents.content.factory.schemas import Scene
    sc = Scene(index=0, visual_desc="v", motion="m", shot_type="средний",
               duration_sec=2.0)
    assert sc.sung_on_screen is False


def test_scene_accepts_sung_on_screen():
    from backend.agents.content.factory.schemas import Scene
    sc = Scene(index=0, visual_desc="певица на крыше", motion="m", shot_type="крупный",
               duration_sec=2.0, dialogue="Солнце над городом", sung_on_screen=True)
    assert sc.sung_on_screen is True
