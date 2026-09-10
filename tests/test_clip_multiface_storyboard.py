"""Смысловая раскадровка песни на 6-8 сцен. Живой LLM не вызывается."""
import asyncio
import json

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_storyboard import (
    ClipScene, build_clip_storyboard, fallback_storyboard)

LYRICS = """[verse]
Сегодня в доме шум и свет
Друзья приехали на праздник

[chorus]
С днём рождения, родной
Мы сегодня все с тобой
"""


class _Router:
    """LLM-роутер, отдающий заранее заданный ответ."""

    def __init__(self, raw):
        self.raw = raw
        self.calls = []

    async def acomplete(self, *, prompt, **kw):
        self.calls.append(prompt)
        return self.raw


def _good(n=6, guests=2):
    """Валидный ответ LLM: n сцен, cast только по существующим участникам."""
    return json.dumps({"scenes": [
        {"beat": f"бит {i}", "prompt_ru": f"кадр {i}",
         "cast": ["hero"] if i % 2 == 0 else [f"guest:{i % guests}"]}
        for i in range(n)]}, ensure_ascii=False)


def _build(raw, *, guests=2, has_together=False):
    router = _Router(raw)
    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному",
        guests=guests, has_together=has_together, router=router))
    return scenes, router


def test_scene_count_covers_the_whole_song():
    """Сцен столько, чтобы клип шёл не короче песни — до потолка.

    Прод-ревью 2026-08-13: «песня ещё не закончилась, а клип уже
    закончился». Хронометраж считался как 7 сцен × 15 с = 105 с и о
    длине песни не знал ничего — трёхминутная песня обрывалась на
    середине.

    Правка 2026-09-08: число сцен ограничено потолком, а хвост длинной
    песни закрывается наездом по уже оплаченному кадру (`assemble_clip`).
    Клип по-прежнему идёт не короче песни — но не ценой покупки сцен:
    двенадцать сцен вместо семи стоили 285 лишних кредитов при том же
    сюжете.
    """
    from backend.agents.content.factory.clip_storyboard import scenes_for_song

    # Песня 3:00 упирается в потолок; остаток добирается хвостом.
    assert scenes_for_song(180.0) == cfg.CLIP_SCENES_HARD_MAX
    # До потолка счёт по-прежнему идёт от длины трека.
    assert scenes_for_song(90.0) == 6
    # Короткая песня не должна давать меньше осмысленного минимума.
    assert scenes_for_song(30.0) == cfg.CLIP_SCENES_MIN
    # Длительность неизвестна (ffprobe отдал 0.0) — прежнее поведение.
    assert scenes_for_song(0.0) == cfg.CLIP_SCENES_MIN


def test_prompt_asks_for_cinematic_scenes_from_the_lyrics():
    """Промпт требует кино по СЮЖЕТУ песни, а не общий праздник.

    Ревью 2026-08-13: сцены шли «просто так» и не следовали за текстом —
    Михаил просил кинематографичную съёмку, привязанную к сюжету песни.
    """
    from backend.agents.content.factory.clip_storyboard import _build_prompt

    prompt = _build_prompt("Четырнадцать лет — наш агатовый свет",
                           event="💍 Свадьба", title="Агатовые сны",
                           guests=1, has_together=True, scenes=12)

    low = prompt.lower()
    assert "кинематограф" in low
    assert "сюжет песни" in low or "по тексту песни" in low
    # Повод не должен подменяться днём рождения из зашитых формулировок.
    assert "именинник" not in low


def test_llm_may_return_more_scenes_than_old_cap():
    """12 запрошенных сцен принимаются, а не бракуются потолком в 8.

    Ловушка: проверка диапазона стояла на CLIP_SCENES_MAX=8, и длинная
    раскадровка молча уходила в фолбэк на 6 сцен — клип снова оказался бы
    короче песни, хотя сцен запросили достаточно.
    """
    payload = {"scenes": [{"beat": f"сцена {i}", "prompt_ru": f"кадр {i}",
                           "cast": ["hero"]} for i in range(12)]}
    router = _Router(json.dumps(payload, ensure_ascii=False))

    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="💍 Свадьба", title="Агатовые сны", guests=0,
        has_together=False, router=router, scenes=12))

    assert len(scenes) == 12, "длинная раскадровка не должна падать в фолбэк"
    assert [s.index for s in scenes] == list(range(12))


def test_scene_count_is_capped_for_absurd_input():
    """Потолок держит стоимость: сцена — это ~50 кредитов.

    Без верхней границы битый ffprobe или часовой файл заказали бы
    сотни сцен и сожгли бы счёт.
    """
    from backend.agents.content.factory.clip_storyboard import scenes_for_song

    assert scenes_for_song(3600.0) == cfg.CLIP_SCENES_HARD_MAX


def test_returns_six_to_eight_scenes_indexed_from_zero():
    """6-8 сцен, index подряд с нуля — по ним считается хронометраж."""
    scenes, _ = _build(_good(7))
    assert cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX
    assert [s.index for s in scenes] == list(range(len(scenes)))
    assert all(isinstance(s, ClipScene) for s in scenes)


def test_cast_references_only_existing_participants():
    """guest:5 при двух гостях — брак: платить за кадр без такого фото нельзя."""
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero", "guest:5"]}
        for _ in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=2)

    for s in scenes:
        for role in s.cast:
            if role.startswith("guest:"):
                assert int(role.split(":")[1]) < 2, f"нет такого гостя: {role}"


def test_hero_present_in_at_least_half_of_scenes():
    """Клип про героя: он обязан быть минимум в половине сцен."""
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр", "cast": ["guest:0"]}
        for _ in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=1)

    with_hero = sum(1 for s in scenes if "hero" in s.cast)
    assert with_hero >= len(scenes) / 2


def test_together_photo_gets_its_own_scene():
    """Есть совместное фото → минимум одна сцена целиком на нём.

    Такая сцена минует seedream: лица подлинные и платить за сборку не надо.
    """
    scenes, _ = _build(_good(6), has_together=True)
    assert any(s.cast == ["together"] for s in scenes)


def test_together_scene_is_never_the_whole_clip():
    """Совместное фото занимает максимум одну сцену.

    Если LLM отдаст ВСЕ сцены с cast=["together"], дописывание героя
    пропустит их все (оно намеренно не трогает together-сцены), и клип
    выйдет из одного фото, показанного шесть раз, — Grok при этом зовут
    6 раз по 45 кр. (~270 кредитов), а задача завершится «успешно» и
    ссылка уйдёт пользователю.
    """
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": f"кадр {i}", "cast": ["together"]}
        for i in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=2, has_together=True)

    together = [s for s in scenes if s.cast == ["together"]]
    assert len(together) <= 1, "совместное фото — одна сцена, не весь клип"
    assert sum(1 for s in scenes if "hero" in s.cast) >= len(scenes) / 2


def test_together_scenes_deduplicated_even_without_hero_shortage():
    """Две together-сцены схлопываются до одной и без нехватки героя."""
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр", "cast": ["together"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["together"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
    ]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=2, has_together=True)

    assert sum(1 for s in scenes if s.cast == ["together"]) == 1
    assert all(s.cast for s in scenes), "пустых сцен быть не должно"


def test_llm_garbage_falls_back_not_crashes():
    """Мусор вместо JSON → фолбэк-раскадровка, задача НЕ падает."""
    scenes, _ = _build("извините, не могу помочь")
    assert cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX
    assert all(s.prompt_ru for s in scenes)


def test_llm_wrong_scene_count_falls_back():
    """3 сцены или 20 — вне договорённых рамок, берём фолбэк."""
    for n in (3, 20):
        scenes, _ = _build(_good(n))
        assert cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX


def test_llm_network_failure_falls_back():
    """LLM недоступен → фолбэк: песня уже оплачена, клип обязан собраться."""

    class _Dead:
        async def acomplete(self, *, prompt, **kw):
            raise RuntimeError("llm down")

    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному",
        guests=2, has_together=False, router=_Dead()))
    assert cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX


def test_fallback_trimmed_to_actual_guests():
    """Фолбэк без гостей не ссылается на гостей — иначе кадр не из чего собрать."""
    scenes = fallback_storyboard(guests=0, has_together=False)
    for s in scenes:
        assert all(not r.startswith("guest:") for r in s.cast)
        assert s.cast, "пустой cast — сцену не из чего собирать"


def test_prompt_carries_lyrics_and_participants():
    """В промпт LLM уходят и песня, и число гостей — иначе сцены не про них."""
    _, router = _build(_good(6), guests=3)
    prompt = router.calls[0]
    assert "Сегодня в доме шум и свет" in prompt
    assert "день рождения" in prompt
    assert "3" in prompt


def test_no_scene_crowds_all_four_faces():
    """Все 4 участника в одном кадре не собираются.

    Дефект живой пробы 03.08: на общем плане с тремя людьми у гостьи
    удлинился нос — лицо занимает мало пикселей уже на кадре seedream.
    Чем больше людей, тем хуже каждое лицо; общий план бережём.
    """
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр",
         "cast": ["hero", "guest:0", "guest:1", "guest:2"]}
        for _ in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=3)
    assert all(len(s.cast) <= 3 for s in scenes), \
        "в кадре не больше трёх лиц — иначе черты плывут"


# --- Настроение песни в раскадровке: картинка не спорит с музыкой ---


def test_prompt_carries_mood_when_given():
    """Настроение задаёт свет, темп и выражения лиц в кадре."""
    router = _Router(_good(6))
    asyncio.run(build_clip_storyboard(
        LYRICS, event="день рождения", title="Родному", guests=2,
        has_together=False, router=router, mood="весёлая"))
    assert "весёлая" in router.calls[0]


def test_prompt_without_mood_unchanged():
    """Настроения нет — блок не добавляется, промпт прежний."""
    with_mood = _Router(_good(6))
    without = _Router(_good(6))
    for r, mood in ((with_mood, "грустная"), (without, "")):
        asyncio.run(build_clip_storyboard(
            LYRICS, event="день рождения", title="Родному", guests=2,
            has_together=False, router=r, mood=mood))
    assert "Настроение песни" in with_mood.calls[0]
    assert "Настроение песни" not in without.calls[0]
