"""Хвост клипа: потолок сцен и добивка наездом вместо покупки сцены."""
import asyncio
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.assembler import XF
from backend.agents.content.factory.clip_pipeline import (assemble_clip,
                                                          build_tail_scene_cmd,
                                                          subtitle_lines)
from backend.agents.content.factory.clip_storyboard import scenes_for_song


# ─── потолок сцен ───

def test_long_song_capped():
    """Длинная песня не покупает сцены сверх потолка.

    Было: ceil(135/15) = 9 сцен. Каждая сверх седьмой — 57 кредитов за
    то, что зритель воспримет как продолжение предыдущей сцены.
    """
    assert scenes_for_song(135.0) == cfg.CLIP_SCENES_HARD_MAX == 7


def test_one_second_no_longer_buys_scene():
    """Одна секунда песни больше не покупает целую сцену.

    Было: 105 с → 7 сцен, 106 с → 8. Разница в секунду стоила 57 кредитов.
    """
    assert scenes_for_song(105.0) == scenes_for_song(106.0)


def test_short_song_keeps_minimum():
    """Короткая песня по-прежнему получает минимум сцен — потолок её не задел."""
    assert scenes_for_song(30.0) == cfg.CLIP_SCENES_MIN


# ─── команда наезда ───

def test_tail_cmd_has_duration_and_zoom():
    """Команда хвоста тянет заданную длину и наезжает медленно."""
    cmd = build_tail_scene_cmd("/tmp/f.png", 20.0, "/tmp/t.mp4")
    assert "-t" in cmd and "20.0" in cmd
    zoom = next(a for a in cmd if "zoompan" in a)
    # Медленнее, чем у still-заглушки (0.0006): хвост бывает длинным, и
    # быстрый зум упёрся бы в потолок масштаба.
    assert "0.0004" in zoom


# ─── субтитры ───

def test_subtitles_follow_actual_length():
    """Субтитры растягиваются на фактическую длину, а не на «сцены × 15».

    Клип с хвостом длиннее, чем сцены: без этого последние строки уехали
    бы вперёд и кончились раньше песни.
    """
    lyrics = "первая\nвторая\nтретья\nчетвёртая"
    by_scenes = subtitle_lines(lyrics, scenes=7)
    by_actual = subtitle_lines(lyrics, scenes=7, video_sec=135.0)
    assert by_actual[-1]["end"] > by_scenes[-1]["end"]
    assert by_actual[-1]["end"] == pytest.approx(135.0, abs=0.1)


def test_subtitles_fallback_without_actual_length():
    """Без фактической длины работает прежний расчёт по сценам."""
    lines = subtitle_lines("одна\nдве", scenes=4)
    assert lines[-1]["end"] == pytest.approx(4 * cfg.CLIP_SCENE_SEC, abs=0.1)


# ─── сборка ───

def _fake_assembly(monkeypatch, tmp_path, calls):
    """Подменяет ffmpeg и загрузку: считаем вызовы, файлов не трогаем."""
    from backend.agents.content.factory import clip_pipeline as cp

    def fake_run(cmd):
        calls.append(cmd)

    async def fake_download(url, dest):
        Path(dest).write_bytes(b"x")
        return dest

    monkeypatch.setattr(cp, "_run_ffmpeg", fake_run)
    monkeypatch.setattr(cp, "_download", fake_download)
    monkeypatch.setattr(cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setattr(cfg, "CLIP_OUTRO_ENABLED", False)


def test_tail_added_when_song_longer(monkeypatch, tmp_path):
    """Песня длиннее сцен — хвост достраивается, сцену не покупаем."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(7)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j1", song_sec=135.0))
    # Хвост виден по вытащенному кадру и наезду.
    assert any("tail_frame.png" in " ".join(map(str, c)) for c in calls)
    assert any("zoompan" in " ".join(map(str, c)) and "0.0004" in " ".join(map(str, c))
               for c in calls)


def test_no_tail_when_scenes_cover_song(monkeypatch, tmp_path):
    """Сцены покрывают песню — хвост не нужен, лишнего прохода ffmpeg нет."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(7)]
    # 7 сцен покрывают 105 − 6×0.5 = 102 с; песня короче.
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j2", song_sec=90.0))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


def test_no_tail_when_gap_tiny(monkeypatch, tmp_path):
    """Хвост меньше порога не строится: человек его не заметит."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(7)]
    # Покрытие 102 с, песня 102.5 — разрыв полсекунды.
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j3", song_sec=102.5))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


def test_no_tail_without_song_length(monkeypatch, tmp_path):
    """Длина неизвестна (ffprobe не смог) — ведём себя как раньше."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"}]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j4", song_sec=0.0))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)
