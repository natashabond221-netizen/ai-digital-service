import pytest
from pydantic import ValidationError
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief, Line, ASSISTANT_ROLE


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


def _scene_kwargs(**over):
    base = dict(index=0, visual_desc="в кадре мастер", motion="наезд",
                shot_type="средний", duration_sec=2.5)
    base.update(over)
    return base


def test_line_defaults_on_screen_true():
    line = Line(role="мастер", text="Привет")
    assert line.on_screen is True


def test_scene_lines_default_empty():
    sc = Scene(**_scene_kwargs())
    assert sc.lines == []


def test_scene_migrates_legacy_dialogue_with_cast():
    # старый storyboard: dialogue + непустой каст → одна on_screen-реплика человека
    sc = Scene(**_scene_kwargs(dialogue="Записал вас на десять",
                               cast_in_scene=["мастер"]))
    assert len(sc.lines) == 1
    assert sc.lines[0].role == "мастер"
    assert sc.lines[0].text == "Записал вас на десять"
    assert sc.lines[0].on_screen is True


def test_scene_migrates_legacy_dialogue_empty_cast_to_assistant():
    # старый storyboard: dialogue без каста → закадровый ассистент (не спорит с валидатором)
    sc = Scene(**_scene_kwargs(dialogue="Готово", cast_in_scene=[]))
    assert len(sc.lines) == 1
    assert sc.lines[0].role == ASSISTANT_ROLE
    assert sc.lines[0].on_screen is False


def test_scene_lines_win_over_legacy_dialogue():
    # если явно передан lines — legacy dialogue игнорируется
    sc = Scene(**_scene_kwargs(dialogue="старое",
                               lines=[{"role": "мастер", "text": "новое", "on_screen": True}]))
    assert [l.text for l in sc.lines] == ["новое"]
