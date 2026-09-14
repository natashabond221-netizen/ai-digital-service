"""Разбор клипа Руслана 2026-09-14: девять сцен и доставка всех фото в кадр.

Четыре дефекта одного прогона:

1. Десятая сцена не влезла — её было видно обрезком. Оплачена целиком
   (~65 кр.), показана долей секунды.
2. Сцены расходились с песней: на третьей — дорога без людей, хотя
   поётся про другое.
3. Совместное фото не попало в клип ни разу.
4. Фото мест не попали в клип ни разу.
"""
import pytest

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.assembler import XF
from backend.agents.content.factory.clip_storyboard import (
    ClipScene, _build_prompt, _parse, fallback_storyboard, scenes_for_song)


# --- 1. Девять сцен вместо десяти -------------------------------------

def test_potolok_scen_devyat():
    """Десятая сцена не влезала в клип — потолок опущен до девяти.

    Прод-ревью 2026-09-14 (клип Руслана): десятая сцена показалась
    обрезком в доли секунды, хотя оплачена целиком. Девять сцен
    покрывают 15×9 − 8×0.5 = 131 с — типичный трек Suno (~130 с)
    укладывается целиком, а остаток закрывается наездом по девятой.
    """
    assert cfg.CLIP_SCENES_HARD_MAX == 9
    assert scenes_for_song(180.0) == 9


def test_devyat_scen_pokryvayut_tipichnyy_trek():
    """131 с покрытия — типичная песня Suno целиком, без стоп-кадра."""
    covered = 9 * cfg.CLIP_SCENE_SEC - 8 * XF
    assert covered == 131.0


def test_dlinnaya_pesnya_zakryvaetsya_hvostom_a_ne_scenoy():
    """Песня длиннее 131 с добивается наездом по девятой сцене.

    Это и просил пользователь: «если не хватает времени — стоп-кадр на
    девятой сцене». Десятую не покупаем ни при какой длине трека.
    """
    for song in (135.0, 145.0, 160.0, 180.0):
        assert scenes_for_song(song) == 9, f"песня {song} с"


def test_korotkaya_pesnya_ne_zadeta_potolkom():
    """Потолок тронул только длинные песни — минимум прежний."""
    assert scenes_for_song(60.0) == cfg.CLIP_SCENES_MIN


# --- 2. Сцены обязаны следовать тексту песни ---------------------------

def test_promt_trebuet_opiratsya_na_stroki_pesni():
    """Сцена без опоры на текст дала «дорогу без людей» на третьей сцене.

    Прод-ревью 2026-09-14: раскадровка шла «драматургией события» в
    отрыве от того, о чём поётся. Промпт обязан требовать привязки
    каждой сцены к конкретному месту текста.
    """
    p = _build_prompt("Мы ловили рыбу на рассвете\nИ смеялись у костра",
                      event="юбилей", title="Руслану", guests=2,
                      has_together=False, scenes=9)
    low = p.lower()
    assert "lyric_ru" in p, "сцена обязана называть строку, которую иллюстрирует"
    assert "по порядку" in low or "последовательно" in low


def test_parse_prinimaet_lyric_ru_i_ne_lomaetsya_bez_nego():
    """Новое поле необязательно: старый ответ LLM обязан разбираться."""
    raw = ('{"scenes": [' + ", ".join(
        '{"beat": "b%d", "prompt_ru": "кадр %d", "cast": ["hero"]}' % (i, i)
        for i in range(9)) + "]}")
    scenes = _parse(raw, guests=0, has_together=False, want=9)
    assert len(scenes) == 9


# --- 3. Совместное фото обязано попасть в клип -------------------------

def test_sovmestnoe_foto_popadaet_v_falbek():
    """Фолбэк обязан показать совместное фото — оно загружено и оплачено.

    Прод-ревью 2026-09-14: совместное фото не попало в клип ни разу.
    """
    scenes = fallback_storyboard(guests=2, has_together=True, scenes=9)
    assert any(s.cast == ["together"] for s in scenes)


def test_sovmestnoe_foto_dostavlyaetsya_kogda_llm_ego_zabyla():
    """LLM не поставила together — код обязан доставить его сам."""
    raw = ('{"scenes": [' + ", ".join(
        '{"beat": "b%d", "prompt_ru": "кадр %d", "cast": ["hero"]}' % (i, i)
        for i in range(9)) + "]}")
    scenes = _parse(raw, guests=1, has_together=True, want=9)
    assert sum(1 for s in scenes if s.cast == ["together"]) >= 1


# --- 4. Фото мест обязаны попасть в клип -------------------------------

def test_mesta_dostavlyayutsya_kogda_llm_ih_zabyla():
    """Все загруженные места обязаны попасть в кадр хотя бы по разу.

    Прод-ревью 2026-09-14: фото мест не попали в клип ни разу. Для
    гостей такая раздача (`_spread_guests`) есть с 2026-09-11, для мест
    страховки не было вовсе — LLM в режиме поздравления их не ставит.
    """
    raw = ('{"scenes": [' + ", ".join(
        '{"beat": "b%d", "prompt_ru": "кадр %d", "cast": ["hero"]}' % (i, i)
        for i in range(9)) + "]}")
    scenes = _parse(raw, guests=1, has_together=False, want=9, places=3)
    shown = {r for s in scenes for r in s.cast if r.startswith("place:")}
    assert shown == {"place:0", "place:1", "place:2"}


def test_mesto_ne_vytesnyaet_lica_iz_kadra():
    """Место добавляется К людям, а не вместо них: оно не занимает слот лица.

    MAX_CAST_PER_SCENE — про лица; место в этот лимит не входит
    (`_fix_cast`). Раздача мест не имеет права выбросить героя.
    """
    raw = ('{"scenes": [' + ", ".join(
        '{"beat": "b%d", "prompt_ru": "кадр %d", "cast": ["hero", "guest:0"]}'
        % (i, i) for i in range(9)) + "]}")
    scenes = _parse(raw, guests=1, has_together=False, want=9, places=2)
    for s in scenes:
        faces = [r for r in s.cast if not r.startswith("place:")]
        assert "hero" in faces, "герой не имеет права быть вытеснен местом"
        assert len([r for r in s.cast if r.startswith("place:")]) <= 1


def test_mesta_v_falbeke_s_geroem():
    """Фолбэк с героем тоже обязан показать места, если они загружены."""
    scenes = fallback_storyboard(guests=1, has_together=False, places=2,
                                 scenes=9)
    shown = {r for s in scenes for r in s.cast if r.startswith("place:")}
    assert shown == {"place:0", "place:1"}


def test_mest_bez_zagruzki_ne_poyavlyaetsya():
    """Мест не загружали — в раскадровке их быть не должно."""
    raw = ('{"scenes": [' + ", ".join(
        '{"beat": "b%d", "prompt_ru": "кадр %d", "cast": ["hero"]}' % (i, i)
        for i in range(9)) + "]}")
    scenes = _parse(raw, guests=1, has_together=False, want=9, places=0)
    assert not any(r.startswith("place:") for s in scenes for r in s.cast)
