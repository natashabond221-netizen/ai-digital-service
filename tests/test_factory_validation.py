import pytest
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.validation import (
    validate_brief, assert_valid_brief, StoryboardError,
)


def _hero():
    return HeroProfile(name="Мастер",
                       appearance="мужчина 40 лет в синей робе, короткая борода, серьёзный взгляд",
                       voice_desc="низкий")


def _scene(index, **over):
    base = dict(index=index, visual_desc="v", motion="m", shot_type="общий",
                duration_sec=2.5, dialogue=None, subtitle_ru="", sfx=None,
                continuity_from_prev=False, last_frame_desc="конец сцены")
    base.update(over)
    return Scene(**base)


def _brief(scenes, **over):
    base = dict(niche="sto", topic="ТО", hero=_hero(), world="сервис",
                style_preset="cinematic", subtitles_enabled=False, scenes=scenes)
    base.update(over)
    return VideoBrief(**base)


def test_valid_brief_passes():
    b = _brief([_scene(0), _scene(1, continuity_from_prev=True)])
    assert validate_brief(b) == []
    assert_valid_brief(b)  # не бросает


def test_no_scenes_is_error():
    assert any("сцен" in e.lower() for e in validate_brief(_brief([])))


def test_index_gap_is_error():
    errs = validate_brief(_brief([_scene(0), _scene(2)]))
    assert any("index" in e.lower() for e in errs)


def test_continuity_on_first_scene_is_error():
    errs = validate_brief(_brief([_scene(0, continuity_from_prev=True)]))
    assert any("перв" in e.lower() for e in errs)


def test_continuity_without_prev_last_frame_is_error():
    errs = validate_brief(_brief([
        _scene(0, last_frame_desc=""),
        _scene(1, continuity_from_prev=True),
    ]))
    assert any("last_frame" in e.lower() for e in errs)


def test_thin_hero_appearance_is_error():
    b = _brief([_scene(0)])
    b.hero.appearance = "мужчина"
    assert any("appearance" in e.lower() for e in validate_brief(b))


def test_total_duration_over_60s_is_error():
    scenes = [_scene(i) for i in range(30)]  # 30 * 2.5 = 75s
    assert any("хронометраж" in e.lower() for e in validate_brief(_brief(scenes)))


def test_assert_raises_on_invalid():
    with pytest.raises(StoryboardError):
        assert_valid_brief(_brief([]))
