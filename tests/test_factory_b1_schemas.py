"""Test cases for content factory schemas with cast support.

Tests for Task 1: Adding role, cast_in_scene, and cast fields.
"""
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief


def _hero(role="мастер"):
    return HeroProfile(name="Иван", appearance="мужчина 40 лет в синей робе",
                       voice_desc="низкий", role=role)


def test_hero_has_role():
    assert _hero().role == "мастер"


def test_hero_role_defaults_empty():
    h = HeroProfile(name="X", appearance="y", voice_desc="z")
    assert h.role == ""


def test_scene_has_cast_in_scene():
    s = Scene(index=0, visual_desc="v", motion="m", shot_type="общий",
              duration_sec=2.0, cast_in_scene=["мастер", "клиент"])
    assert s.cast_in_scene == ["мастер", "клиент"]


def test_scene_cast_defaults_empty():
    s = Scene(index=0, visual_desc="v", motion="m", shot_type="общий", duration_sec=2.0)
    assert s.cast_in_scene == []


def test_videobrief_has_cast():
    brief = VideoBrief(niche="sto", topic="ТО", hero=_hero(),
                       world="сервис", style_preset="cinematic",
                       cast=[_hero("мастер"), _hero("клиент")])
    assert [h.role for h in brief.cast] == ["мастер", "клиент"]
