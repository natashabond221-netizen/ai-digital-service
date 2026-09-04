"""Сборка кадров из НЕСКОЛЬКИХ фото. Живой KIE не вызывается."""
import asyncio
from unittest.mock import patch

from backend.agents.content.factory import clip_pipeline as cp
from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.clip_storyboard import ClipScene

PHOTOS = {"hero": "/m/hero.jpg", "guest:0": "/m/g0.jpg",
          "guest:1": "/m/g1.jpg", "together": "/m/all.jpg"}


class _Kie:
    """KieClient, записывающий полученные payload'ы вместо похода в сеть."""

    def __init__(self):
        self.calls = []

    async def create_and_wait(self, *, model, input, **kw):
        self.calls.append({"model": model, "input": input})
        return f"http://kie/frame{len(self.calls)}.png", "task-1"


def _run(scenes, photos=PHOTOS):
    """Гоняет build_frames с подменёнными KIE и загрузкой файлов."""
    kie = _Kie()
    uploaded = []

    async def fake_upload(path):
        uploaded.append(path)
        return f"http://up{path}"

    with patch.object(cp, "KieClient", lambda **kw: kie), \
         patch.object(cp, "upload_file", new=fake_upload), \
         patch.dict("os.environ", {"KIE_API_KEY": "x"}):
        frames = asyncio.run(cp.build_frames(scenes, photos=photos))
    return frames, kie, uploaded


def test_all_scene_participants_go_to_frame_model():
    """Двое участников → в image_urls уходят ОБА фото, а не одно."""
    scenes = [ClipScene(index=0, beat="тост", prompt_ru="тост за столом",
                        cast=["hero", "guest:0"])]
    frames, kie, _ = _run(scenes)

    urls = kie.calls[0]["input"]["image_urls"]
    assert len(urls) == 2, "оба участника должны приехать референсами"
    assert frames[0]["index"] == 0
    assert frames[0]["frame_url"]


def test_reference_order_matches_prompt():
    """Порядок фото в image_urls совпадает с порядком в промпте.

    Порядок проговаривается по номерам («Фото 1 — именинник»): без этого
    модель вправе слепить разных людей в одно лицо (выверено пробой 03.08).
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0", "guest:1"])]
    frames, kie, uploaded = _run(scenes)

    assert uploaded[:3] == ["/m/hero.jpg", "/m/g0.jpg", "/m/g1.jpg"]
    prompt = kie.calls[0]["input"]["prompt"]
    assert prompt.index("Фото 1") < prompt.index("Фото 2") < prompt.index("Фото 3")


def test_prompt_names_participants_by_role():
    """Участники названы ролями — модель не должна слепить их в одного."""
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"]

    assert "герой" in prompt.lower()
    assert "гост" in prompt.lower()
    assert "НЕ смешивай" in prompt


def test_prompt_does_not_hardcode_birthday():
    """Слово «именинник» не зашито: повод бывает не день рождения.

    Прод-ревью 2026-08-13: клип на рубиновую свадьбу (40 лет вдвоём)
    получил сюжет про день рождения с гостями. Причина — промпт КАЖДОГО
    кадра звал героя «именинник, главный герой праздника», и модель семь
    сцен подряд рисовала именины.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].lower()

    assert "именинник" not in prompt
    assert "праздника" not in prompt


def test_text_ban_is_last_line_and_hard():
    """Жёсткий запрет текста — ПОСЛЕДНЕЙ строкой.

    Мягкую формулировку seedream игнорирует: пойман кадр с надписью
    «Через года, через огонь и лёд» (проба 2026-07-20).
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].strip()

    assert prompt.endswith("Кадр БЕЗ ЕДИНОЙ БУКВЫ.")
    assert "ЗАПРЕЩЕНО" in prompt


def test_frame_model_contract_is_seedream5():
    """Кадр клипа идёт в seedream/5-lite-image-to-image ЕЁ полями.

    Прод 04.09.2026: qwen3 дорисовала герою волосы, а дочери сменила
    причёску, и она же отбила прогон по рейт-лимиту Alibaba
    («Requests rate limit exceeded», 0 из 11 сцен). Ушли на Seedream 5
    Lite — другой провайдер, тот же 2K на `quality="basic"`.

    ⚠ Ловушка контракта: пропорции у Seedream зовутся `aspect_ratio`, а
    `image_size`/`resolution` (поля Qwen) она не знает вовсе. Все четыре
    поля обязательные — без любого прилетает 4xx.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    payload = kie.calls[0]["input"]

    assert kie.calls[0]["model"] == cfg.CLIP_FRAME_MODEL
    assert payload["aspect_ratio"] == "9:16", "у Seedream пропорции — aspect_ratio"
    assert payload["quality"] == cfg.CLIP_FRAME_QUALITY
    assert payload["image_urls"], "референсы едут массивом image_urls"
    # Поля Qwen не должны просочиться: именно они дают 4xx.
    assert "image_size" not in payload
    assert "resolution" not in payload
    assert "prompt_extend" not in payload
    # У Seedream нет negative_prompt — запреты живут в самом промпте.
    assert "negative_prompt" not in payload


def test_frame_prompt_carries_bans_without_negative_prompt():
    """Запреты переехали в промпт: штатного negative_prompt у Seedream нет.

    У Qwen «текст в кадре» и «непропорционально большая голова» ловились
    отдельным полем. Потеряй мы их при переезде — вернулись бы оба
    прод-дефекта разом.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].lower()

    assert "голова" in prompt, "диспропорция головы — жалоба с прода 13.08"
    assert "текст" in prompt or "надпис" in prompt
    assert "коллаж" in prompt, "склейка двух кадров — проба 23.08"


def test_content_factory_keeps_seedream_contract():
    """Контент-фабрика остаётся на seedream — клип её не задевает.

    Обе фичи раньше читали одни константы. Переключи мы их на месте,
    media_nodes.py послал бы seedream'у поля nano-banana и молча упал.
    """
    assert cfg.KIE_SCENE_FRAME_MODEL == "seedream/4.5-edit"
    assert cfg.KIE_SCENE_FRAME_QUALITY == "basic"
    assert cfg.CLIP_FRAME_MODEL != cfg.KIE_SCENE_FRAME_MODEL


def test_together_photo_skips_seedream():
    """Сцена на совместном фото идёт в Grok напрямую.

    Лица там подлинные — платить seedream 6.5 кредита за пересборку незачем.
    """
    scenes = [ClipScene(index=0, beat="общий", prompt_ru="все вместе",
                        cast=["together"])]
    frames, kie, uploaded = _run(scenes)

    assert kie.calls == [], "seedream не должен вызываться на together"
    assert frames[0]["frame_url"] == "http://up/m/all.jpg"
    assert uploaded == ["/m/all.jpg"]


def test_prompt_demands_correct_body_proportions():
    """Промпт требует правильных пропорций головы и тела.

    Прод 2026-08-13: «голова непропорционально телу». Причина — требование
    «лицо должно занимать заметную часть кадра»: модель понимала его
    буквально и раздувала голову, вместо того чтобы подвести камеру.
    Крупность плана задаётся планом, а не размером головы.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"]
    low = prompt.lower()

    assert "пропорц" in low, "пропорции тела должны быть оговорены явно"
    # Формулировка, из-за которой голова раздувалась, вернуться не должна.
    assert "занимать заметную часть кадра" not in low


def test_prompt_asks_for_close_enough_faces():
    """Промпт требует средний/крупный план — против дефекта «нос на общем плане».

    Проба 03.08: на общем плане с тремя людьми у гостьи удлинился нос уже на
    кадре seedream, потому что лицо занимало мало пикселей.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:0"])]
    _, kie, _ = _run(scenes)
    prompt = kie.calls[0]["input"]["prompt"].lower()

    assert "крупно" in prompt or "крупный план" in prompt
    assert "лица" in prompt


def test_scenes_keep_order_despite_parallelism():
    """Кадры возвращаются по порядку сцен — из них клеится клип."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(4)]
    frames, _, _ = _run(scenes)
    assert [f["index"] for f in frames] == [0, 1, 2, 3]


def test_missing_photo_for_role_is_skipped():
    """Роль без фото не роняет сборку: кадр строится по тем, что есть."""
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр",
                        cast=["hero", "guest:2"])]
    frames, kie, _ = _run(scenes, photos={"hero": "/m/hero.jpg"})

    assert len(kie.calls[0]["input"]["image_urls"]) == 1
    assert frames[0]["frame_url"]


def test_one_failing_scene_does_not_kill_the_clip():
    """Сорвавшаяся сцена отдаётся заглушкой, остальные доезжают.

    Прод 04.09.2026: 11 сцен ушли в Seedream залпом, Alibaba отбила по
    рейт-лимиту, и `asyncio.gather` без `return_exceptions` уронил ВЕСЬ
    прогон — 0 из 11 сцен, ни одной видеогенерации, клип мёртв за 40
    секунд. Соседняя `render_scenes` так не падает: у неё сцена переживает
    сбой заглушкой. Кадры получают ту же устойчивость.
    """
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(3)]
    kie = _Kie()
    calls = {"n": 0}
    original = kie.create_and_wait

    async def flaky(*, model, input, **kw):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("Requests rate limit exceeded")
        return await original(model=model, input=input, **kw)

    kie.create_and_wait = flaky

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "KieClient", lambda **kw: kie), \
         patch.object(cp, "upload_file", new=fake_upload), \
         patch.dict("os.environ", {"KIE_API_KEY": "x"}):
        frames = asyncio.run(cp.build_frames(scenes, photos=PHOTOS,
                                             retries=1))

    assert len(frames) == 3, "клип не должен терять сцены целиком"
    assert [f["index"] for f in frames] == [0, 1, 2], "порядок сцен сохранён"
    assert all(f["frame_url"] for f in frames), "у каждой сцены есть кадр"


def test_failed_frame_falls_back_to_reference_photo():
    """Кадр не собрался — в сцену идёт исходное фото участника.

    Дыры в клипе быть не должно: фото героя честнее, чем пропавшая сцена,
    и за него уже заплачено загрузкой.
    """
    scenes = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]
    kie = _Kie()

    async def always_fails(*, model, input, **kw):
        raise RuntimeError("rate limit")

    kie.create_and_wait = always_fails

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "KieClient", lambda **kw: kie), \
         patch.object(cp, "upload_file", new=fake_upload), \
         patch.dict("os.environ", {"KIE_API_KEY": "x"}):
        frames = asyncio.run(cp.build_frames(scenes, photos=PHOTOS,
                                             retries=1))

    assert frames[0]["frame_url"] == "http:///m/hero.jpg".replace(
        "http://", "http://up"), "фолбэк — загруженное фото героя"


def test_frames_are_not_sent_all_at_once():
    """Запросы к сборщику кадра идут пачками, а не залпом.

    Рейт-лимит провайдера — не разовая случайность: 11 одновременных
    запросов отбиваются у любого. Ограничитель параллельности держит
    число одновременных задач в пределах CLIP_FRAME_CONCURRENCY.
    """
    scenes = [ClipScene(index=i, beat="b", prompt_ru=f"кадр {i}",
                        cast=["hero"]) for i in range(8)]
    kie = _Kie()
    live = {"now": 0, "peak": 0}

    async def watched(*, model, input, **kw):
        live["now"] += 1
        live["peak"] = max(live["peak"], live["now"])
        await asyncio.sleep(0)
        live["now"] -= 1
        return f"http://kie/f{len(kie.calls)}.png", "t"

    kie.create_and_wait = watched

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "KieClient", lambda **kw: kie), \
         patch.object(cp, "upload_file", new=fake_upload), \
         patch.dict("os.environ", {"KIE_API_KEY": "x"}):
        asyncio.run(cp.build_frames(scenes, photos=PHOTOS))

    assert live["peak"] <= cfg.CLIP_FRAME_CONCURRENCY, (
        f"одновременно ушло {live['peak']} запросов — залп по рейт-лимиту")
