import pytest
from pydantic import ValidationError
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _scene(**over):
    base = dict(index=0, visual_desc="машина въезжает в бокс", motion="камера вслед",
                shot_type="общий", duration_sec=2.5, dialogue=None, subtitle_ru="",
                sfx=None, continuity_from_prev=False, last_frame_desc="машина в боксе")
    base.update(over)
    return Scene(**base)


def test_scene_roundtrips_all_fields():
    s = _scene(dialogue="Привет", subtitle_ru="Привет", continuity_from_prev=True)
    assert s.index == 0 and s.duration_sec == 2.5
    assert s.continuity_from_prev is True
    assert s.subtitle_ru == "Привет"


def test_videobrief_nests_hero_and_scenes():
    hero = HeroProfile(name="Мастер", appearance="мужчина 40 лет, синяя роба",
                       voice_desc="низкий спокойный")
    brief = VideoBrief(niche="sto", topic="агент-напоминалка о ТО", hero=hero,
                       world="автосервис, тёплый свет", style_preset="cinematic",
                       subtitles_enabled=True, scenes=[_scene()])
    assert brief.hero.name == "Мастер"
    assert brief.scenes[0].index == 0
    assert brief.subtitles_enabled is True


def test_hero_ref_image_optional():
    h = HeroProfile(name="X", appearance="y", voice_desc="z")
    assert h.ref_image_path is None


def test_scene_requires_duration():
    with pytest.raises(ValidationError):
        Scene(index=0, visual_desc="a", motion="b", shot_type="общий",
              dialogue=None, subtitle_ru="", sfx=None,
              continuity_from_prev=False, last_frame_desc="c")  # нет duration_sec


def test_hero_profile_has_voice_fields():
    from backend.agents.content.factory.schemas import HeroProfile
    h = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="мастер")
    assert h.gender == "" and h.age == "adult" and h.voice_id == ""
    h2 = HeroProfile(name="И", appearance="a"*25, voice_desc="v", role="клиент",
                     gender="female", age="young", voice_id="X1")
    assert h2.gender == "female" and h2.age == "young" and h2.voice_id == "X1"
