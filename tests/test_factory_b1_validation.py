from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.validation import validate_brief


def _hero(role):
    return HeroProfile(name=role, appearance="мужчина 40 лет в синей робе, борода",
                       voice_desc="низкий", role=role)


def _scene(index, cast, **over):
    base = dict(index=index, visual_desc="v", motion="m", shot_type="общий",
                duration_sec=2.0, cast_in_scene=cast, last_frame_desc="конец")
    base.update(over)
    return Scene(**base)


def _brief(scenes, cast):
    return VideoBrief(niche="sto", topic="ТО", hero=cast[0], world="сервис",
                      style_preset="cinematic", cast=cast, scenes=scenes)


def test_cast_role_in_known_roles_passes():
    cast = [_hero("мастер"), _hero("клиент")]
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["мастер", "клиент"])], cast)
    assert validate_brief(b, known_roles={"мастер", "клиент"}) == []


def test_unknown_role_is_error():
    cast = [_hero("мастер")]
    b = _brief([_scene(0, ["приёмщик"])], cast)
    errs = validate_brief(b, known_roles={"мастер"})
    assert any("приёмщик" in e for e in errs)


def test_without_known_roles_cast_rule_inactive():
    cast = [_hero("мастер")]
    b = _brief([_scene(0, ["ктоугодно"])], cast)
    # без known_roles правило каста не активно — ошибок про роль нет
    assert not any("роль" in e.lower() for e in validate_brief(b))
