"""Склейка клипа кусками — без цепочки xfade на все сцены сразу.

Прод 13.10.2026: два клипа по 15 сцен (+ финальная карточка = 16 входов)
не склеились. Одна команда ffmpeg с цепочкой xfade держала в памяти кадры
всех сцен: замер на VPS — 2.1 ГБ и рост, при 3.8 ГБ на весь сервер. Первый
прогон убит таймаутом 600 с, во втором перезапустился воркер uvicorn.
Оплаченные сцены лежали на диске, а клип не доехал.
"""
import asyncio
import shutil
import subprocess
from unittest.mock import AsyncMock, patch

import pytest

from backend.agents.content.factory import assembler as asm
from backend.agents.content.factory import clip_pipeline as cp


def _inputs(cmd: list[str]) -> int:
    return cmd.count("-i")


def test_no_ffmpeg_call_opens_more_than_two_inputs():
    """Сколько бы ни было сцен, каждый вызов ffmpeg берёт не больше двух входов."""
    paths = [f"/w/norm_{i}.mp4" for i in range(16)]
    cmds, _ = asm.build_clip_concat_cmds(paths, [9.3] * 16, "/w/concat.mp4",
                                         "/w", transitions=["fade", "fadeblack"])

    assert cmds
    assert max(_inputs(c) for c in cmds) <= 2


def test_transitions_cycle_over_joints():
    """Переходы идут по стыкам по кругу — как в прежней цепочке."""
    paths = [f"/w/{i}.mp4" for i in range(4)]
    cmds, _ = asm.build_clip_concat_cmds(paths, [3.0] * 4, "/w/out.mp4", "/w",
                                         transitions=["fade", "circleopen"])

    kinds = [k for c in cmds for k in ("fade", "circleopen")
             if f"xfade=transition={k}:" in " ".join(c)]
    assert kinds == ["fade", "circleopen", "fade"]


def test_listing_alternates_bodies_and_transitions():
    """В список склейки куски идут по порядку: тело, переход, тело…"""
    paths = [f"/w/{i}.mp4" for i in range(3)]
    _, listing = asm.build_clip_concat_cmds(paths, [3.0] * 3, "/w/out.mp4", "/w")

    names = [line.split("'")[1].rsplit("/", 1)[-1]
             for line in listing.splitlines()]
    assert names == ["piece_b0.mp4", "piece_x0.mp4", "piece_b1.mp4",
                     "piece_x1.mp4", "piece_b2.mp4"]


def test_assemble_clip_on_sixteen_scenes_stays_light():
    """Сам клип идёт новым путём: продовский случай, 15 сцен + хвост."""
    ran = []
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done",
               "sec": 9.3} for i in range(16)]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download", new=AsyncMock(side_effect=lambda u, d: d)):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     lyrics="Строка", job_id="job-16"))

    assert max(_inputs(c) for c in ran) <= 2
    assert not any(" ".join(c).count("xfade") > 1 for c in ran), \
        "цепочка переходов в одной команде — то, что уронило прод"


FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")


@pytest.mark.skipif(not FFMPEG, reason="нужен ffmpeg")
def test_real_ffmpeg_length_matches_xfade_math(tmp_path):
    """Живой ffmpeg: длина = Σ сцен − стыки × XF, как у прежней цепочки.

    От длины картинки считаются титры: уедет хронометраж — караоке
    разойдётся с пением.
    """
    durations = [2.0, 3.0, 2.5, 2.0]
    paths = []
    for i, d in enumerate(durations):
        p = tmp_path / f"n{i}.mp4"
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
             "-i", f"testsrc=size=72x128:rate=30:duration={d + 0.4}",
             "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
             "-t", str(d + 0.4), "-pix_fmt", "yuv420p", str(p)],
            check=True)
        paths.append(str(p))
    dest = tmp_path / "out.mp4"

    cmds, listing = asm.build_clip_concat_cmds(paths, durations, str(dest),
                                               str(tmp_path),
                                               transitions=["fade", "circleopen"])
    for c in cmds[:-1]:
        subprocess.run(c, check=True, capture_output=True)
    (tmp_path / "pieces.txt").write_text(listing)
    subprocess.run(cmds[-1], check=True, capture_output=True)

    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(dest)], capture_output=True, text=True, check=True)
    expected = sum(durations) - (len(durations) - 1) * asm.XF
    assert float(out.stdout) == pytest.approx(expected, abs=0.1)
