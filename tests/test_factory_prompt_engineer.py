"""Тесты для prompt_engineer: сборщик provider-специфичного промпта сцены.

TDD: тест → fail → implementation → pass.
"""
from backend.agents.content.factory.schemas import HeroProfile, Scene, VideoBrief
from backend.agents.content.factory.prompt_engineer import build_scene_prompt, engineer_all


def _cast():
    return [HeroProfile(name="Иван", appearance="МАСТЕР_ВНЕШНОСТЬ_МАРКЕР",
                        voice_desc="низкий", role="мастер"),
            HeroProfile(name="Пётр", appearance="КЛИЕНТ_ВНЕШНОСТЬ_МАРКЕР",
                        voice_desc="звонкий", role="клиент")]


def _brief(scenes):
    cast = _cast()
    return VideoBrief(niche="sto", topic="ТО", hero=cast[0],
                      world="WORLD_МАРКЕР сервис", style_preset="cinematic",
                      cast=cast, scenes=scenes)


def _scene(index, cast, cont=False, **over):
    base = dict(index=index, visual_desc="машина в боксе", motion="проезд",
                shot_type="общий", duration_sec=2.0, cast_in_scene=cast,
                continuity_from_prev=cont, last_frame_desc="машина у ворот")
    base.update(over)
    return Scene(**base)


def test_prompt_includes_world_and_only_scene_cast_appearance():
    b = _brief([_scene(0, ["мастер"])])
    p = build_scene_prompt(b, b.scenes[0], provider="grok")
    assert "WORLD_МАРКЕР" in p
    assert "МАСТЕР_ВНЕШНОСТЬ_МАРКЕР" in p       # мастер в сцене → его внешность есть
    assert "КЛИЕНТ_ВНЕШНОСТЬ_МАРКЕР" not in p   # клиента в сцене нет → его внешности нет


def test_continuity_tail_only_when_flag():
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["мастер"], cont=True)])
    p0 = build_scene_prompt(b, b.scenes[0], provider="grok")
    p1 = build_scene_prompt(b, b.scenes[1], provider="grok")
    assert "продолжается" not in p0.lower()      # у первой continuity нет
    assert "продолжается" in p1.lower()           # у второй — есть хвост


def test_few_shot_included_when_provided():
    b = _brief([_scene(0, ["мастер"])])
    p = build_scene_prompt(b, b.scenes[0], provider="grok",
                           few_shot=["ПРИМЕР_ПРОМПТА_МАРКЕР"])
    assert "ПРИМЕР_ПРОМПТА_МАРКЕР" in p


def test_engineer_all_returns_dicts_per_scene():
    b = _brief([_scene(0, ["мастер"]), _scene(1, ["клиент"], cont=True)])
    out = engineer_all(b, provider="grok")
    assert len(out) == 2
    assert out[0]["index"] == 0 and out[0]["is_continuity"] is False
    assert out[1]["is_continuity"] is True
    assert out[0]["provider_prompt"]  # непустой


def test_continuity_on_first_scene_no_negative_index():
    """Защита от negative indexing: сцена с index=0 и continuity_from_prev=True.

    Тест проверяет, что при index==0 хвост continuity НЕ добавляется
    (т.к. нет предыдущей сцены), и не происходит обращения к scenes[-1].
    """
    b = _brief([_scene(0, ["мастер"], cont=True)])
    p = build_scene_prompt(b, b.scenes[0], provider="grok")
    # Хвост не должен содержаться в промпте (нет "продолжается")
    assert "продолжается" not in p.lower()
    # Проверяем, что промпт всё ещё содержит основное содержимое
    assert "Сцена 0" in p
    assert "МАСТЕР_ВНЕШНОСТЬ_МАРКЕР" in p
