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
    # До потолка счёт по-прежнему идёт от длины трека: короткая песня
    # покупает меньше сцен, чем длинная.
    assert cfg.CLIP_SCENES_MIN <= scenes_for_song(90.0) < scenes_for_song(120.0)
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
    # Формулировка ужесточена 2026-09-14: вместо общего «веди сюжет песни»
    # промпт требует делить ТЕКСТ на куски по порядку и называть строку,
    # которую иллюстрирует сцена. Причина — прод-ревью клипа Руслана:
    # сцены с песней почти не совпадали.
    assert "текст песни" in low and "по порядку" in low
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
    """Совместное фото занимает максимум треть клипа, не весь клип.

    Если LLM отдаст ВСЕ сцены с cast=["together"], дописывание героя
    пропустит их все (оно намеренно не трогает together-сцены), и клип
    выйдет из одного фото, показанного шесть раз, — модель при этом зовут
    6 раз по 57 кр. (~390 кредитов), а задача завершится «успешно» и
    ссылка уйдёт пользователю.
    """
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": f"кадр {i}", "cast": ["together"]}
        for i in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=2, has_together=True)

    together = [s for s in scenes if s.cast == ["together"]]
    assert len(together) <= max(1, len(scenes) // 3), \
        "совместное фото — до трети клипа, не весь клип"
    assert sum(1 for s in scenes if "hero" in s.cast) >= len(scenes) / 2


def test_together_scenes_trimmed_to_share_of_the_clip():
    """Лишние together-сцены срезаются по доле клипа, а не «все кроме одной».

    В шестисценном клипе доля — две сцены: групповое фото надёжнее сборки
    лиц по одному, и держать его в одной сцене из шести незачем. Третья
    уже подменяется героем.
    """
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр", "cast": ["together"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["together"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["together"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
        {"beat": "b", "prompt_ru": "кадр", "cast": ["hero"]},
    ]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=2, has_together=True)

    assert sum(1 for s in scenes if s.cast == ["together"]) == 2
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

    Потолок опущен до двух 10.09.2026: причина — identity blending, а не
    прежние «мало пикселей на лицо» от пробы 03.08. Подробности потолка —
    в tests/test_clip_cast_cap.py.
    """
    raw = json.dumps({"scenes": [
        {"beat": "b", "prompt_ru": "кадр",
         "cast": ["hero", "guest:0", "guest:1", "guest:2"]}
        for _ in range(6)]}, ensure_ascii=False)
    scenes, _ = _build(raw, guests=3)
    assert all(len(s.cast) <= 2 for s in scenes), \
        "в кадре не больше двух лиц — иначе лица смешиваются"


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


def test_every_guest_appears_at_least_once_at_full_house():
    """Восемь гостей и десять сцен: каждый попадает в кадр хотя бы раз.

    Пользователь отметил человека «в клип» и платит за прогон, где его
    нет вовсе, — продуктовый брак. Потолок лиц в кадре два, поэтому
    девять человек показываются в РАЗНЫХ сценах, а не одновременно.
    """
    from backend.agents.content.factory.clip_storyboard import (
        ClipScene, _spread_guests)

    scenes = [ClipScene(index=i, beat=f"b{i}", prompt_ru=f"p{i}",
                        cast=["hero", "guest:0"]) for i in range(10)]
    _spread_guests(scenes, guests=8)

    seen = {r for s in scenes for r in s.cast if r.startswith("guest:")}
    assert seen == {f"guest:{i}" for i in range(8)}, \
        f"не попали в клип: {set(range(8)) - {int(r.split(':')[1]) for r in seen}}"
    # Потолок лиц в кадре не нарушен ни в одной сцене.
    assert all(len([r for r in s.cast if not r.startswith("place:")]) <= 2
               for s in scenes)


def test_max_cast_per_scene_stays_two():
    """РЕГРЕСС: больше двух лиц в кадре не собираем ни при каком числе гостей.

    Свыше двух персонажей вендорские гайды называют зоной identity
    blending, и прод 2026-09-10 это подтвердил: модель продублировала
    героя и дорисовала посторонних. Рост CLIP_MAX_GUESTS до восьми этот
    потолок НЕ отменяет.
    """
    from backend.agents.content.factory.clip_storyboard import MAX_CAST_PER_SCENE

    assert MAX_CAST_PER_SCENE == 2


def test_fallback_carries_as_many_guests_as_it_can_hold():
    """Фолбэк берётся при любом отказе LLM — терять там людей нельзя.

    Ёмкость фолбэка ограничена: сцен CLIP_SCENES_MAX, лиц в кадре два, и
    герой занимает слот в большинстве сцен. Требуем не «всех восьмерых», а
    чтобы раздача выжала максимум — свободных слотов не осталось.
    """
    scenes = fallback_storyboard(guests=8, has_together=False)
    free = [s for s in scenes
            if len([r for r in s.cast if not r.startswith("place:")]) < 2]
    assert not free, f"остались пустые слоты: {[s.cast for s in free]}"
    seen = {r for s in scenes for r in s.cast if r.startswith("guest:")}
    assert len(seen) >= 6, f"в фолбэк влезло всего {len(seen)} гостей"


def test_two_together_scenes_allowed_in_a_long_clip():
    """Совместное фото может занять до трети клипа, но не весь клип.

    Групповое фото идёт в кадр ЦЕЛИКОМ и лица держит (проверено Михаилом на
    проде) — это самый надёжный кадр в клипе, и запирать его в одну сцену
    из десяти незачем. Но и весь клип из одного снимка, показанного десять
    раз, — не клип: прежний потолок в одну сцену стоял именно против этого.
    """
    payload = {"scenes": [{"beat": f"с{i}", "prompt_ru": f"кадр {i}",
                           "cast": (["together"] if i in (2, 7) else ["hero"])}
                          for i in range(10)]}
    router = _Router(json.dumps(payload, ensure_ascii=False))

    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="🎂 День рождения", title="Песня", guests=1,
        has_together=True, router=router, scenes=10))

    assert sum(1 for s in scenes if s.cast == ["together"]) == 2


def test_clip_never_becomes_one_photo_shown_over_and_over():
    """РЕГРЕСС: раскадровка целиком из together режется потолком.

    Клип из одного фото, показанного десять раз, стоил бы 656 кредитов.
    """
    payload = {"scenes": [{"beat": f"с{i}", "prompt_ru": f"кадр {i}",
                           "cast": ["together"]} for i in range(10)]}
    router = _Router(json.dumps(payload, ensure_ascii=False))

    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="🎂 День рождения", title="Песня", guests=1,
        has_together=True, router=router, scenes=10))

    togethers = sum(1 for s in scenes if s.cast == ["together"])
    assert togethers <= max(1, len(scenes) // 3), \
        f"{togethers} сцен из одного фото — это уже не клип"
    assert any("hero" in s.cast for s in scenes)


def test_fallback_honours_requested_scene_count():
    """Фолбэк тоже даёт запрошенное число сцен, а не всегда семь.

    Фолбэк берётся при ЛЮБОМ отказе LLM, и до этой правки он игнорировал
    `scenes`: песня 130.8 с получила бы семь сцен (покрытие 102 с) и 29 с
    застывшего кадра — ровно тот дефект, против которого считается
    `scenes_for_song`. Сцены при нехватке повторяются по кругу: показать
    драматургию дважды лучше, чем показать стоп-кадр.
    """
    router = _Router("не могу помочь")

    scenes = asyncio.run(build_clip_storyboard(
        LYRICS, event="🎂 День рождения", title="Песня", guests=2,
        has_together=False, router=router, scenes=10))

    assert len(scenes) == 10
    assert [s.index for s in scenes] == list(range(10))


def test_fallback_still_defaults_to_max_without_a_request():
    """Без запроса число сцен прежнее — старые вызовы не сломаны."""
    scenes = fallback_storyboard(guests=1, has_together=False)
    assert cfg.CLIP_SCENES_MIN <= len(scenes) <= cfg.CLIP_SCENES_MAX
