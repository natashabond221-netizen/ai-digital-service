"""Потолок лиц в кадре: два, а не три.

Вендорские гайды: свыше двух персонажей в кадре регулярно дают identity
blending и пространственную путаницу. Прод-ревью 2026-09-10 — ровно этот
случай: в сцене с тремя лицами герой оказался продублирован (три человека
из двух референсов).

Прежний потолок 3 стоял по пробе 03.08, когда кадр собирал seedream и
причина была другая — «лицо занимает мало пикселей». Сборщика кадра больше
нет, а проблема осталась и стала другой.
"""
import asyncio
import json

from backend.agents.content.factory.clip_storyboard import (
    MAX_CAST_PER_SCENE, _fix_cast, build_clip_storyboard, fallback_storyboard)

LYRICS = "[verse]\nСегодня в доме шум и свет\nДрузья приехали на праздник\n"


class _Router:
    """LLM-роутер, отдающий заранее заданный ответ."""

    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    async def acomplete(self, *, prompt, **kw):
        self.calls.append(prompt)
        return self.raw


def _faces(cast):
    """Лица в составе — места в потолок не входят."""
    return [r for r in cast if not r.startswith("place:")]


def test_cap_is_two():
    """Константа опущена до двух: потолок про identity blending."""
    assert MAX_CAST_PER_SCENE == 2


def test_fix_cast_keeps_at_most_two_faces():
    """Три гостя от LLM обрезаются до двух лиц."""
    out = _fix_cast(["hero", "guest:0", "guest:1"], guests=2,
                    has_together=False)
    assert len(_faces(out)) == 2
    assert out == ["hero", "guest:0"]


def test_place_passes_on_top_of_two_faces():
    """Место сверх двух лиц проходит: потолок про лица, не про кадр целиком."""
    out = _fix_cast(["hero", "guest:0", "place:0"], guests=2,
                    has_together=False, places=1)
    assert out == ["hero", "guest:0", "place:0"]
    assert len(_faces(out)) == 2


def test_together_scene_is_not_trimmed():
    """Совместное фото — готовая сцена, лица из референсов там не собираются."""
    out = _fix_cast(["together", "hero", "guest:0"], guests=2,
                    has_together=True)
    assert out == ["together"]


def test_hero_backfill_does_not_swell_the_cast():
    """Дописывание героя не раздувает состав сверх двух лиц.

    Раскадровка без героя дописывает его в сцены; при потолке 2 он выбивает
    второго гостя, а не встаёт третьим.
    """
    raw = json.dumps({"scenes": [
        {"beat": f"б{i}", "prompt_ru": f"кадр {i}",
         "cast": ["guest:0", "guest:1"]} for i in range(6)]},
        ensure_ascii=False)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=2,
        has_together=False, router=_Router(raw)))
    assert all(len(_faces(s.cast)) <= 2 for s in scenes)
    assert any("hero" in s.cast for s in scenes)


def test_no_scene_carries_more_than_two_faces():
    """Ни одна сцена не несёт больше двух лиц — ни от LLM, ни после правок."""
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр",
         "cast": ["hero", "guest:0", "guest:1", "guest:2"]}
        for _ in range(6)]}, ensure_ascii=False)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=3,
        has_together=False, router=_Router(raw)))
    assert all(len(_faces(s.cast)) <= 2 for s in scenes)


def test_fallback_storyboard_respects_the_cap():
    """Фолбэк-раскадровка тоже укладывается в два лица."""
    scenes = fallback_storyboard(guests=3, has_together=False)
    assert all(len(_faces(s.cast)) <= 2 for s in scenes)


def test_storyboard_prompt_asks_for_no_more_than_two():
    """Промпт раскадровщика просит не больше двух человек в кадре."""
    router = _Router(json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]}
        for _ in range(6)]}, ensure_ascii=False))
    asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=2,
        has_together=False, router=router))
    assert "не больше 2 человек" in router.calls[0]


def test_cast_trim_is_logged(caplog):
    """Отрезание состава видно в логах, а не молчаливо.

    При потолке 2 третий гость из ответа LLM теперь отрезается — это
    правильно, но должно быть заметно при разборе прод-прогона.
    """
    import logging

    from backend.agents.content.factory import clip_storyboard as sb

    seen: list[str] = []
    orig = sb.logger.debug
    sb.logger.debug = lambda msg, *a, **kw: seen.append(str(msg))
    try:
        _fix_cast(["hero", "guest:0", "guest:1"], guests=2,
                  has_together=False)
    finally:
        sb.logger.debug = orig
    assert seen, "обрезание состава не залогировано"


def test_no_log_when_nothing_is_trimmed():
    """Состав в пределах потолка не пишет в лог ничего."""
    from backend.agents.content.factory import clip_storyboard as sb

    seen: list[str] = []
    orig = sb.logger.debug
    sb.logger.debug = lambda msg, *a, **kw: seen.append(str(msg))
    try:
        _fix_cast(["hero", "guest:0"], guests=2, has_together=False)
    finally:
        sb.logger.debug = orig
    assert not seen


# --- Продуктовый инвариант: загруженное фото обязано попасть в клип ----


def test_every_guest_with_a_photo_appears_in_some_scene():
    """Каждый гость с фото попадает хотя бы в ОДНУ сцену.

    При потолке 2 и дописывании героя третий гость может оказаться выбит
    из всех сцен подряд: в каждой остаётся герой + один гость, а третьего
    некуда поставить. Пользователь при этом загрузил его фото и платит за
    клип, где этого человека нет вовсе, — продуктовый регресс.

    Лечится балансировкой распределения гостей по сценам, а не возвратом
    потолка обратно: три лица в кадре и есть причина дефекта 10.09.
    """
    raw = json.dumps({"scenes": [
        {"beat": f"б{i}", "prompt_ru": f"кадр {i}",
         "cast": ["hero", "guest:0"]} for i in range(6)]},
        ensure_ascii=False)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=3,
        has_together=False, router=_Router(raw)))
    seen = {r for s in scenes for r in s.cast}
    for i in range(3):
        assert f"guest:{i}" in seen, f"гость guest:{i} не попал ни в одну сцену"
    assert all(len(_faces(s.cast)) <= 2 for s in scenes)


def test_fallback_shows_every_guest_too():
    """Фолбэк-раскадровка тоже показывает всех гостей с фото.

    Фолбэк написан на `guest:0`; без раздачи гости №2 и №3 не появились бы
    в клипе никогда — а фолбэк берётся при любом отказе LLM.
    """
    scenes = fallback_storyboard(guests=3, has_together=False)
    seen = {r for s in scenes for r in s.cast}
    for i in range(3):
        assert f"guest:{i}" in seen, f"гость guest:{i} не попал ни в одну сцену"


def test_balancing_does_not_touch_together_scene():
    """Балансировка не трогает сцену совместного фото."""
    raw = json.dumps({"scenes": [
        {"beat": f"б{i}", "prompt_ru": f"кадр {i}",
         "cast": ["together"] if i == 2 else ["hero", "guest:0"]}
        for i in range(6)]}, ensure_ascii=False)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=3,
        has_together=True, router=_Router(raw)))
    together = [s for s in scenes if s.cast == ["together"]]
    assert len(together) == 1, "сцена совместного фото должна остаться одна"


def test_hero_stays_in_at_least_half_the_scenes_after_balancing():
    """Балансировка не выбивает героя из половины сцен.

    Клип — поздравление конкретному человеку; раздача гостей не имеет
    права стоить герою присутствия в кадре.
    """
    raw = json.dumps({"scenes": [
        {"beat": f"б{i}", "prompt_ru": f"кадр {i}",
         "cast": ["hero", "guest:0"]} for i in range(6)]},
        ensure_ascii=False)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=3,
        has_together=False, router=_Router(raw)))
    with_hero = sum(1 for s in scenes if "hero" in s.cast)
    assert with_hero * 2 >= len(scenes)
