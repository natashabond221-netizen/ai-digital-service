"""Генерация сцен: параллельность, повторы, заглушка, кэш прогона."""
import asyncio
import json
from unittest.mock import patch

import pytest

from backend.agents.content.factory.clip_pipeline import render_scenes
from backend.agents.content.factory.media_clients import OutOfCreditsError

SCENES = [{"index": i, "prompt": f"кадр {i}", "frame_url": f"http://x/{i}.png"}
          for i in range(5)]


def test_all_scenes_rendered():
    async def ok(prompt, *, image_url, **kw):
        return f"http://v/{image_url[-5]}.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=ok))
    assert len(res) == 5
    assert all(r["status"] == "done" for r in res)


def test_retries_then_succeeds():
    """Первая попытка падает, вторая проходит — сцена спасена."""
    calls = {"n": 0}

    async def flaky(prompt, *, image_url, **kw):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("upstream timed out")
        return "http://v/ok.mp4"

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=flaky,
                                    backoff_sec=0))
    assert res[0]["status"] == "done"
    assert calls["n"] == 2


def test_falls_back_to_still_after_retries():
    """Исчерпав повторы, сцена становится статичным кадром, а не дырой."""
    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("boom")

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                                    retries=2, backoff_sec=0))
    assert res[0]["status"] == "still"
    assert res[0]["path"] == "http://x/0.png"


def test_slot_released_between_retries():
    """Зависшая сцена не держит слот на повторе — иначе конвейер встаёт.

    Две сцены, лимит 1. Первая падает и уходит на повтор; вторая обязана
    успеть проскочить, а не ждать окончания всех попыток первой.
    """
    order = []

    async def fail_first(prompt, *, image_url, **kw):
        if image_url.endswith("0.png"):
            order.append("first-try")
            raise RuntimeError("boom")
        order.append("second-scene")
        return "http://v/ok.mp4"

    asyncio.run(render_scenes(SCENES[:2], video_fn=fail_first,
                              concurrency=1, retries=2, backoff_sec=0))
    assert order.index("second-scene") < len(order) - 1, \
        "вторая сцена должна пройти до последней попытки первой"


def test_backoff_waits_between_attempts():
    """Между попытками есть пауза — мгновенный повтор отобьётся так же."""
    slept = []

    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("429")

    async def fake_sleep(sec):
        slept.append(sec)

    with patch.object(asyncio, "sleep", new=fake_sleep):
        asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                                  retries=3, backoff_sec=5))
    assert slept == [5, 10], "пауза растёт линейно, после последней не спим"


def test_concurrency_is_bounded():
    """Одновременных задач не больше лимита — иначе KIE отобьёт по лимитам."""
    peak = {"now": 0, "max": 0}

    async def slow(prompt, *, image_url, **kw):
        peak["now"] += 1
        peak["max"] = max(peak["max"], peak["now"])
        await asyncio.sleep(0.01)
        peak["now"] -= 1
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES, video_fn=slow, concurrency=2))
    assert peak["max"] <= 2


def test_progress_callback_fires():
    """Прогресс сообщается по мере готовности — для SSE."""
    seen = []

    async def ok(prompt, *, image_url, **kw):
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES, video_fn=ok,
                              on_progress=lambda d, t: seen.append((d, t))))
    assert seen[-1] == (5, 5)


def test_order_preserved():
    """Результат отсортирован по index, несмотря на параллельность."""
    async def jittery(prompt, *, image_url, **kw):
        await asyncio.sleep(0.01 if "0" in image_url else 0)
        return "http://v/x.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=jittery))
    assert [r["index"] for r in res] == [0, 1, 2, 3, 4]


def test_cached_scene_is_not_regenerated(tmp_path):
    """Готовая сцена берётся из кэша — повтор прогона за неё не платит."""
    cache = tmp_path / "job-1"
    cache.mkdir()
    (cache / "scene_0.json").write_text(
        json.dumps({"path": "http://v/cached0.mp4", "status": "done"}),
        encoding="utf-8")
    calls = []

    async def video(prompt, *, image_url, **kw):
        calls.append(image_url)
        return "http://v/fresh.mp4"

    res = asyncio.run(render_scenes(SCENES, video_fn=video,
                                    cache_dir=str(cache)))
    assert res[0]["path"] == "http://v/cached0.mp4"
    assert len(calls) == 4, "нулевая сцена из кэша, остальные четыре платные"


def test_successful_scene_is_cached(tmp_path):
    """Успешная сцена ложится в кэш — переживёт падение соседней."""
    cache = tmp_path / "job-2"

    async def video(prompt, *, image_url, **kw):
        return "http://v/x.mp4"

    asyncio.run(render_scenes(SCENES[:1], video_fn=video,
                              cache_dir=str(cache)))
    saved = json.loads((cache / "scene_0.json").read_text(encoding="utf-8"))
    assert saved["path"] == "http://v/x.mp4"


def test_still_fallback_is_not_cached(tmp_path):
    """Заглушку не кэшируем: при повторе стоит попробовать снова."""
    cache = tmp_path / "job-3"
    cache.mkdir()

    async def always_fail(prompt, *, image_url, **kw):
        raise RuntimeError("boom")

    asyncio.run(render_scenes(SCENES[:1], video_fn=always_fail,
                              retries=1, backoff_sec=0, cache_dir=str(cache)))
    assert not (cache / "scene_0.json").exists()


def test_corrupt_cache_falls_back_to_generation(tmp_path):
    """Битый файл кэша не роняет прогон, сцена генерится заново."""
    cache = tmp_path / "job-4"
    cache.mkdir()
    (cache / "scene_0.json").write_text("{не json", encoding="utf-8")

    async def video(prompt, *, image_url, **kw):
        return "http://v/fresh.mp4"

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=video,
                                    cache_dir=str(cache)))
    assert res[0]["path"] == "http://v/fresh.mp4"


def test_no_retry_on_out_of_credits():
    """Нехватка денег НЕ повторяется: повтор — гарантированный отказ.

    Прод 13.08.2026: на 6-й сцене из 7 кончился баланс, и код честно
    сделал вторую попытку — с тем же 402. Бессмысленный круг ожидания
    на пустом кошельке.
    """
    calls = []

    async def broke(prompt, *, image_url, **kw):
        calls.append(image_url)
        raise OutOfCreditsError("Credits insufficient")

    with pytest.raises(OutOfCreditsError):
        asyncio.run(render_scenes(SCENES[:1], video_fn=broke, retries=3))
    # Просили 3 попытки — сделана одна: повторять нечем.
    assert len(calls) == 1


def test_out_of_credits_stops_the_run():
    """Кончились деньги — прогон встаёт, остальные сцены не пытаются.

    Прод 13.08.2026: баланс кончился на 6-й сцене, а конвейер продолжил
    дёргать оставшиеся. Каждая такая попытка — либо новый отказ, либо, при
    случайном пополнении, оплата половины клипа, которая всё равно не
    соберётся целиком.
    """
    seen = []

    async def broke_on_third(prompt, *, image_url, **kw):
        seen.append(image_url)
        if len(seen) >= 3:
            raise OutOfCreditsError("Credits insufficient")
        return f"http://v/{image_url[-5]}.mp4"

    with pytest.raises(OutOfCreditsError):
        asyncio.run(render_scenes(SCENES, video_fn=broke_on_third,
                                  concurrency=1, retries=2))
    # Сцены после отказа даже не пробовались: 5 в списке, вызовов 3.
    assert len(seen) == 3


def test_other_errors_still_retry():
    """Обычный сбой повторяется как раньше — 402 не должен сломать retry."""
    calls = []

    async def flaky(prompt, *, image_url, **kw):
        calls.append(image_url)
        raise RuntimeError("Internal Error")

    res = asyncio.run(render_scenes(SCENES[:1], video_fn=flaky, retries=3,
                                    backoff_sec=0))
    assert len(calls) == 3
    assert res[0]["status"] == "still"
