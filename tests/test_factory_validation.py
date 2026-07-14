import pytest
from backend.agents.content.factory.schemas import (
    HeroProfile, Scene, VideoBrief, Line, ASSISTANT_ROLE,
)
from backend.agents.content.factory.validation import (
    validate_brief, assert_valid_brief, StoryboardError,
)


def _hero_old():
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
    base = dict(niche="sto", topic="ТО", hero=_hero_old(), world="сервис",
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


def _hero(role):
    return HeroProfile(name=role.title(), appearance="x" * 30, role=role,
                       voice_desc="test")


def _brief_v2(scenes, cast):
    return VideoBrief(niche="auto", topic="t", hero=cast[0], world="w",
                      style_preset="cinematic", cast=cast, scenes=scenes)


def _scene_v2(lines, cast_in_scene, index=0):
    return Scene(index=index, visual_desc="v", motion="m", shot_type="средний",
                 duration_sec=2.0, cast_in_scene=cast_in_scene, lines=lines)


def test_two_on_screen_lines_rejected_for_music_clip():
    cast = [_hero("мастер"), _hero("клиент")]
    sc = _scene_v2([Line(role="мастер", text="а", on_screen=True),
                   Line(role="клиент", text="б", on_screen=True)],
                  cast_in_scene=["мастер", "клиент"])
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=True)
    assert any("on_screen" in e.lower() for e in errors)


def test_on_screen_role_must_be_in_cast_in_scene_for_music_clip():
    cast = [_hero("мастер"), _hero("клиент")]
    sc = _scene_v2([Line(role="клиент", text="а", on_screen=True)],
                  cast_in_scene=["мастер"])  # клиент говорит, но его нет в кадре
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=True)
    assert any("клиент" in e for e in errors)


def test_assistant_on_screen_rejected_for_music_clip():
    cast = [_hero("мастер")]
    sc = _scene_v2([Line(role=ASSISTANT_ROLE, text="а", on_screen=True)],
                  cast_in_scene=["мастер"])
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=True)
    assert any(ASSISTANT_ROLE in e for e in errors)


def test_valid_mixed_scene_passes():
    cast = [_hero("клиент")]
    sc = _scene_v2([Line(role=ASSISTANT_ROLE, text="Записал", on_screen=False),
                   Line(role="клиент", text="Спасибо", on_screen=True)],
                  cast_in_scene=["клиент"])
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=True)
    assert errors == []


def test_multiline_assistant_brief_passes_when_not_music_clip():
    """Закадр-поворот: sales_reels multi-line + assistant-реплика без явного
    on_screen (default True) должна проходить — on_screen игнорируется вне music_clip."""
    cast = [_hero("клиент")]
    sc = _scene_v2([Line(role=ASSISTANT_ROLE, text="Записал"),
                   Line(role="клиент", text="Спасибо")],
                  cast_in_scene=["клиент"])
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=False)
    assert not any("on_screen" in e.lower() or ASSISTANT_ROLE in e for e in errors)


def test_same_multiline_assistant_brief_still_rejected_for_music_clip():
    """Тот же бриф под is_music_clip=True — инвариант липсинка не ослаблен."""
    cast = [_hero("клиент")]
    sc = _scene_v2([Line(role=ASSISTANT_ROLE, text="Записал"),
                   Line(role="клиент", text="Спасибо")],
                  cast_in_scene=["клиент"])
    errors = validate_brief(_brief_v2([sc], cast), is_music_clip=True)
    assert any("on_screen" in e.lower() for e in errors)
    assert any(ASSISTANT_ROLE in e for e in errors)
