"""Сцены клипа по смыслу и по времени пения.

Прод-ревью 06.10 (клип родителям на День пожилого человека): сцена «мама
Тоня несёт пирог» шла свои 10 секунд, а песня в это время пела уже про
папу Вову и трактор. Сцены были равной длины, пение — нет. Теперь сцена
длится ровно столько, сколько поётся её смысловой кусок.
"""
import math

import pytest

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.assembler import XF
from backend.agents.content.factory.clip_storyboard import (ClipScene,
                                                            time_scenes)


def _lines(starts: list[float], last_end: float) -> list[dict]:
    """Строки с таймкодами: конец строки — начало следующей."""
    ends = starts[1:] + [last_end]
    return [{"start": s, "end": e, "text": f"строка {i + 1}"}
            for i, (s, e) in enumerate(zip(starts, ends))]


def _scene(i: int, cast=("hero",)) -> ClipScene:
    return ClipScene(index=i, beat=f"бит {i}", prompt_ru=f"кадр {i}",
                     cast=list(cast))


def _starts_in_concat(scenes: list[ClipScene]) -> list[float]:
    """Где каждая сцена начинается в склейке: стык съедает XF."""
    out, t = [], 0.0
    for s in scenes:
        out.append(round(t, 3))
        t += s.duration - XF
    return out


def test_scene_starts_when_its_first_line_is_sung():
    """Сцена про папу начинается, когда начинают петь про папу.

    Ровно жалоба Михаила: картинка обязана совпадать с пением, а не с
    секундомером. Первая сцена забирает вступление с нуля.
    """
    # Строки 1-3 — мама (с 4 с), строки 4-6 — папа (с 13.5 с), 7-8 — финал.
    lines = _lines([4.0, 7.0, 10.0, 13.5, 17.0, 21.0, 25.0, 29.0], 33.0)
    scenes = time_scenes([_scene(0), _scene(1), _scene(2)], [0, 3, 6], lines)

    assert len(scenes) == 3
    assert _starts_in_concat(scenes) == [0.0, 13.5, 25.0]


def test_last_scene_ends_after_last_sung_word():
    """Последняя сцена доходит до конца пения — хвост дальше закрывает сборка."""
    lines = _lines([0.0, 5.0, 10.0], 14.0)
    scenes = time_scenes([_scene(0), _scene(1)], [0, 1], lines)

    total = sum(s.duration for s in scenes) - (len(scenes) - 1) * XF
    assert total == pytest.approx(14.0 + cfg.CLIP_SCENE_END_PAD_SEC)


def test_long_meaning_is_split_into_shots_no_longer_than_model_allows():
    """Кусок длиннее 15 с снимается двумя кадрами про одно и то же.

    Модель видео даёт сцену не длиннее 15 с; длинный припев иначе
    пришлось бы обрывать стоп-кадром.
    """
    lines = _lines([0.0, 10.0, 20.0, 31.0], 40.0)
    scenes = time_scenes([_scene(0), _scene(1)], [0, 3], lines)

    assert len(scenes) == 4  # 31 с → 3 кадра, 9 с + хвост → 1
    assert all(s.duration <= cfg.CLIP_SCENE_MAX_SEC for s in scenes)
    assert [s.prompt_ru.startswith("кадр 0") for s in scenes] == [
        True, True, True, False]
    assert _starts_in_concat(scenes)[3] == pytest.approx(31.0)
    assert [s.index for s in scenes] == [0, 1, 2, 3]


def test_split_shot_asks_for_another_angle():
    """Продолжение снимается с другого ракурса — иначе два одинаковых кадра."""
    lines = _lines([0.0, 25.0], 30.0)
    scenes = time_scenes([_scene(0), _scene(1)], [0, 1], lines)

    assert scenes[0].prompt_ru == "кадр 0"
    assert scenes[1].prompt_ru != "кадр 0"
    assert "ракурс" in scenes[1].prompt_ru


def test_scene_without_photos_is_split_at_text_model_length():
    """Сцена без фото идёт в text-to-video, а там длина сцены — 10 с.

    Контракт длительностей Grok text-to-video не выверен; запрашиваем ту же
    длину, что и раньше, поэтому и кусок не длиннее её.
    """
    lines = _lines([0.0, 14.0], 20.0)
    scenes = time_scenes([_scene(0, cast=()), _scene(1, cast=())], [0, 1],
                         lines)

    assert len(scenes) == 3
    assert all(s.duration <= cfg.CLIP_SCENE_SEC for s in scenes)


def test_too_short_meaning_merges_into_previous_scene():
    """Кусок короче 4 с не снимается: модель меньше 4 с не делает.

    Кадр на 2 секунды зритель читает как мелькание, поэтому такой кусок
    отдаётся предыдущей сцене.
    """
    lines = _lines([0.0, 10.0, 12.0, 20.0], 24.0)
    scenes = time_scenes([_scene(0), _scene(1), _scene(2)], [0, 1, 2], lines)

    assert [s.prompt_ru for s in scenes] == ["кадр 0", "кадр 2"]
    assert _starts_in_concat(scenes) == [0.0, 12.0]


def test_first_line_is_forced_to_cover_intro():
    """Первая сцена всегда с нуля — иначе вступление осталось бы без картинки."""
    lines = _lines([6.0, 10.0, 14.0], 20.0)
    scenes = time_scenes([_scene(0), _scene(1)], [1, 2], lines)

    assert _starts_in_concat(scenes) == [0.0, 14.0]


# --- Сценарист: смысловая разметка по спетым строкам -----------------------

import asyncio  # noqa: E402
import json  # noqa: E402

from backend.agents.content.factory.clip_storyboard import \
    build_clip_storyboard  # noqa: E402

# 12 строк по 4 с: мама (1-4), папа (5-8), вместе (9-12).
SUNG = _lines([2.0 + 4 * i for i in range(12)], 50.0)
SUNG[0]["text"] = "Мама Тоня пироги печёт"
SUNG[4]["text"] = "Папа Вова трактор чинит"


class _Router:
    def __init__(self, raw):
        self.raw, self.calls = raw, []

    async def acomplete(self, *, prompt, **kw):
        self.calls.append(prompt)
        return self.raw


def _answer(first_lines):
    return json.dumps({"scenes": [
        {"beat": f"бит {i}", "prompt_ru": f"кадр {i}", "cast": ["hero"],
         "first_line": n} for i, n in enumerate(first_lines)]},
        ensure_ascii=False)


def _board(raw):
    router = _Router(raw)
    scenes = asyncio.run(build_clip_storyboard(
        "текст", event="День пожилого человека", title="Родным",
        guests=0, has_together=False, router=router, scenes=6,
        lines=SUNG))
    return scenes, router


def test_writer_sees_numbered_sung_lines_with_time():
    """Сценарист размечает СПЕТЫЕ строки: номер, время и текст рядом."""
    _, router = _board(_answer([1, 3, 5, 7, 9, 11]))

    prompt = router.calls[0]
    assert "1. [0:02] Мама Тоня пироги печёт" in prompt
    assert "5. [0:18] Папа Вова трактор чинит" in prompt
    assert "first_line" in prompt


def test_scene_borders_follow_writer_first_lines():
    """Граница сцены — первое слово строки, которую назвал сценарист."""
    scenes, _ = _board(_answer([1, 3, 5, 7, 9, 11]))

    assert len(scenes) == 6
    assert _starts_in_concat(scenes) == [0.0, 10.0, 18.0, 26.0, 34.0, 42.0]


def test_broken_first_lines_fall_back_to_even_split_by_lines():
    """Номера строк вразнобой — режем поровну по СТРОКАМ, а не по секундам.

    Даже запасная нарезка держится за пение: граница сцены всё равно
    встаёт на начало спетой строки.
    """
    scenes, _ = _board(_answer([1, 9, 5, 7, 99, 11]))

    assert _starts_in_concat(scenes) == [0.0, 10.0, 18.0, 26.0, 34.0, 42.0]


def test_llm_failure_still_gives_timed_scenes():
    """Отказ LLM — фолбэк-раскадровка, но длины сцен всё равно по пению."""
    scenes, _ = _board("не json")

    assert scenes and all(s.duration for s in scenes)
    assert _starts_in_concat(scenes)[1] == 10.0


def test_without_timings_scenes_stay_fixed_length():
    """Песня без таймкодов Suno — прежнее поведение, длина не задаётся."""
    router = _Router(_answer([1, 3, 5, 7, 9, 11]))
    scenes = asyncio.run(build_clip_storyboard(
        "текст", event="юбилей", title="т", guests=0, has_together=False,
        router=router, scenes=6))

    assert all(s.duration is None for s in scenes)
    assert "first_line" not in router.calls[0]


# --- Генерация, сборка, смета ----------------------------------------------

from pathlib import Path  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from backend.agents.content.factory import clip_pipeline as cp  # noqa: E402


class _Video:
    def __init__(self):
        self.calls = []

    async def __call__(self, prompt, *, image_urls=None, **kw):
        self.calls.append(kw)
        return f"http://kie/v{len(self.calls)}.mp4"


def _render(scenes):
    video = _Video()

    async def fake_upload(path):
        return f"http://up{path}"

    with patch.object(cp, "upload_file", new=fake_upload):
        out = asyncio.run(cp.render_scenes(
            scenes, photos={"hero": "/m/h.jpg"}, video_fn=video,
            text_video_fn=video, backoff_sec=0))
    return out, video


def test_model_gets_scene_length_rounded_up_within_its_range():
    """Модель снимает целые секунды 4-15: просим с запасом, лишнее режет сборка."""
    scenes = [ClipScene(index=0, beat="b", prompt_ru="к", cast=["hero"],
                        duration=10.833),
              ClipScene(index=1, beat="b", prompt_ru="к", cast=["hero"],
                        duration=2.5)]
    out, video = _render(scenes)

    assert sorted(c["duration"] for c in video.calls) == [4, 11]
    assert [o["sec"] for o in out] == [10.833, 2.5]


def test_fixed_scene_keeps_old_request():
    """Сцена без длины (песня без таймкодов) — запрос прежний, без duration."""
    out, video = _render([ClipScene(index=0, beat="b", prompt_ru="к",
                                    cast=["hero"])])

    assert "duration" not in video.calls[0]
    assert out[0].get("sec") is None


def test_text_scene_keeps_verified_request_length():
    """Сцена без фото не шлёт duration: контракт Grok text-to-video не выверен."""
    _, video = _render([ClipScene(index=0, beat="b", prompt_ru="к", cast=[],
                                  duration=7.5)])

    assert "duration" not in video.calls[0]


def test_assembly_uses_each_scene_length_and_trims(monkeypatch, tmp_path):
    """Склейка берёт длину каждой сцены и обрезает исходник до неё."""
    calls, concat = [], {}

    async def fake_download(url, dest):
        Path(dest).write_bytes(b"x")
        return dest

    def fake_concat(paths, durations, dest, workdir, **kw):
        concat["durations"] = list(durations)
        return [["ffmpeg", "concat", dest]], ""

    monkeypatch.setattr(cp, "_run_ffmpeg", calls.append)
    monkeypatch.setattr(cp, "_download", fake_download)
    monkeypatch.setattr(cp.asm, "build_clip_concat_cmds", fake_concat)
    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CLIP_OUTRO_ENABLED", False)
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done",
               "sec": 13.0},
              {"index": 1, "path": "http://v/1.mp4", "status": "done",
               "sec": 9.25}]
    asyncio.run(cp.assemble_clip(videos, music_path=None, lyrics="строка",
                                 job_id="j"))

    assert concat["durations"] == [13.0, 9.25]
    norms = [c for c in calls if any("norm_" in str(a) for a in c)]
    assert ["-t", "13.0"] == norms[0][-3:-1]
    assert ["-t", "9.25"] == norms[1][-3:-1]


def test_budget_counts_requested_seconds_not_scenes():
    """Смета — по заказанным секундам: сцены теперь разной длины."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru="к", cast=["hero"],
                        duration=d) for i, d in enumerate([14.5, 6.2, 3.0])]

    assert cp.scenes_seconds(scenes) == 15 + 7 + 4
    assert cp.scene_cost(3, seconds=26) == math.ceil(
        26 * cp.CREDITS_PER_SEC * cp.COST_SAFETY_MARGIN)
    with patch.object(cp, "fetch_credits", new=AsyncMock(return_value=100)):
        with pytest.raises(cp.OutOfCreditsError):
            asyncio.run(cp.ensure_budget(scenes=3, seconds=26))


def test_fixed_scenes_seconds_match_old_estimate():
    """Без длин смета та же, что раньше: сцены × CLIP_SCENE_SEC."""
    scenes = [ClipScene(index=i, beat="b", prompt_ru="к") for i in range(5)]

    assert cp.scenes_seconds(scenes) == 5 * cfg.CLIP_SCENE_SEC


# --- Задача клипа: тайминги до раскадровки ---------------------------------

def test_job_reads_timings_before_storyboard_and_reuses_them(tmp_path):
    """Тайминги читаются ДО раскадровки: из них и режутся сцены.

    Раньше они читались только на сборке — для субтитров, — и картинка
    о пении ничего не знала. Читаются один раз: в сборку уходят те же.
    """
    from backend.agents.content.factory import clip_job as cj
    from tests.test_clip_multiface_job import _draft, _factory, _photos

    Session_ = _factory()

    def fac():
        return Session_()

    seen: dict = {}
    timed = [ClipScene(index=i, beat="b", prompt_ru="к", cast=["hero"],
                       duration=d) for i, d in enumerate([12.4, 6.0])]

    async def fake_sb(lyrics, **kw):
        seen["lines"] = kw.get("lines")
        return timed

    async def fake_budget(**kw):
        seen["budget"] = kw

    timings = AsyncMock(return_value=SUNG)
    assemble = AsyncMock(return_value="/media/clip/final.mp4")
    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=_photos(tmp_path, 1), session_factory=fac)
    with patch.object(cj, "_lyric_timings", new=timings), \
         patch.object(cj, "build_clip_storyboard", new=fake_sb), \
         patch.object(cj, "ensure_budget", new=fake_budget), \
         patch.object(cj, "render_scenes", new=AsyncMock(return_value=[
             {"index": i, "path": "http://v/0.mp4", "status": "done"}
             for i in range(2)])), \
         patch.object(cj, "assemble_clip", new=assemble), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["lines"] is SUNG
    assert timings.await_count == 1
    assert assemble.await_args.kwargs["timings"] is SUNG
    assert seen["budget"] == {"scenes": 2, "seconds": 13 + 6}
