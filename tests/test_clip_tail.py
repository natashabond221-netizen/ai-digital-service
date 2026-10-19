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
    """Песня сверх покрытия потолка не покупает сцены сверх него.

    Потолок покрывает `HARD_MAX × CLIP_SCENE_SEC` минус xfade-стыки.
    Всё, что длиннее, закрывается хвостом и замедлением — сцену сверх
    потолка не покупаем ни при какой длине трека.
    """
    assert scenes_for_song(1800.0) == cfg.CLIP_SCENES_HARD_MAX


def test_typical_suno_song_has_no_stop_frame_tail():
    """Прод 2026-09-11: 130.8 с — хвост-стоп-кадр обязан исчезнуть.

    Было семь сцен (покрытие 102 с) и 28.8 с застывшей картинки — четверть
    клипа. Сцен теперь заказывается столько, чтобы остаток уложился в
    CLIP_TAIL_MAX_SEC.
    """
    n = scenes_for_song(130.8)
    covered = n * cfg.CLIP_SCENE_SEC - (n - 1) * XF
    assert 130.8 - covered <= cfg.CLIP_TAIL_MAX_SEC


def test_scene_count_keeps_tail_within_cap_across_lengths():
    """Для любой песни в пределах покрытия хвост не больше потолка.

    Верхняя граница — покрытие потолка сцен: дальше хвост по
    определению больше потолка и закрывается замедлением, а не сценой.
    """
    cap = (cfg.CLIP_SCENES_HARD_MAX * cfg.CLIP_SCENE_SEC
           - (cfg.CLIP_SCENES_HARD_MAX - 1) * XF)
    for song in (88.0, 100.0, 117.0, 125.0, cap):
        n = scenes_for_song(song)
        covered = n * cfg.CLIP_SCENE_SEC - (n - 1) * XF
        assert song - covered <= cfg.CLIP_TAIL_MAX_SEC, f"песня {song} с"


def test_one_second_still_does_not_buy_a_scene_around_the_old_break():
    """Инвариант «секунда не покупает сцену» сохранён НЕ везде — только
    точка разрыва переехала.

    Это принятый компромисс правки 2026-09-11: хвост-стоп-кадр в четверть
    клипа хуже, чем лишняя сцена у песен на границе. Гистерезис не вводим.
    Проверяем, что у старой границы (105/106 с) разрыва больше нет.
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


def _covered(n: int) -> float:
    """Сколько секунд покрывают n сцен после склейки (та же формула, что в коде)."""
    return n * cfg.CLIP_SCENE_SEC - max(n - 1, 0) * XF


def test_tail_added_when_song_longer(monkeypatch, tmp_path):
    """Песня длиннее сцен — хвост достраивается, сцену не покупаем."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(7)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j1", song_sec=_covered(7) + 30.0))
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
    # Песня заведомо короче покрытия семи сцен.
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j2", song_sec=_covered(7) - 10.0))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


def test_no_tail_when_gap_tiny(monkeypatch, tmp_path):
    """Хвост меньше порога не строится: человек его не заметит."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(7)]
    # Разрыв полсекунды — короче CLIP_TAIL_MIN_SEC.
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j3", song_sec=_covered(7) + 0.5))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


def test_no_tail_without_song_length(monkeypatch, tmp_path):
    """Длина неизвестна (ffprobe не смог) — ведём себя как раньше."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": 0, "path": "http://v/0.mp4", "status": "done"}]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="j4", song_sec=0.0))
    assert not any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


# ─── потолок хвоста ───

def test_tail_is_clamped_to_cap(monkeypatch, tmp_path):
    """Хвост режется по потолку: застывший кадр в четверть клипа — брак,
    который прод 2026-09-11 и показал.

    Песня длиннее покрытия на 14.5 с: замедление последних сцен
    закрывает разрыв, а остаток хвоста режется по потолку.
    """
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(10)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="jc", song_sec=_covered(10) + 14.5))
    # Команда наезда узнаётся по zoompan: norm_tail.mp4 рядом — это уже
    # нормализация готового хвоста, длины в ней нет.
    tails = [c for c in calls if any("zoompan" in str(a) for a in c)
             and "-t" in c]
    assert tails, "хвост должен строиться: покрытие короче песни"
    for cmd in tails:
        dur = float(cmd[cmd.index("-t") + 1])
        assert dur <= cfg.CLIP_TAIL_MAX_SEC + XF + 0.01, \
            f"хвост {dur} с сверх потолка {cfg.CLIP_TAIL_MAX_SEC}"


def test_slowdown_never_exceeds_its_own_cap(monkeypatch, tmp_path):
    """Замедление не сильнее ×1.35 на сцену: дальше оно читается как
    подтормаживание, а не как выдержанный финал."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(10)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="jf", song_sec=200.0))
    # Только команда замедления: куски склейки тоже несут setpts (сброс
    # времени куска), но к замедлению отношения не имеют.
    for cmd in (c for c in calls if Path(str(c[-1])).name.startswith("slow_")):
        arg = next((a for a in cmd if "setpts" in str(a)), None)
        if arg:
            factor = float(str(arg).split("=")[1].split("*")[0])
            assert factor <= cfg.CLIP_SLOWDOWN_MAX + 0.001


def test_absurdly_long_song_degrades_to_tail_not_crash(monkeypatch, tmp_path):
    """Песня длиннее всего, что закрывают сцены и замедление, — деградация.

    Клип обязан быть не короче музыки, поэтому хвост всё-таки тянется; но
    это исключение, и оно должно быть видно в логе, а не только в файле.
    """
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(10)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="jd", song_sec=300.0))
    assert any("tail_frame.png" in " ".join(map(str, c)) for c in calls)


def test_short_gap_does_not_slow_scenes(monkeypatch, tmp_path):
    """Разрыв в пределах потолка хвоста замедления не вызывает."""
    calls: list = []
    _fake_assembly(monkeypatch, tmp_path, calls)
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(10)]
    asyncio.run(assemble_clip(videos, music_path=None, lyrics="строка",
                              job_id="jn",
                              song_sec=_covered(10) + cfg.CLIP_TAIL_MAX_SEC - 2.5))
    assert not any(Path(str(c[-1])).name.startswith("slow_") for c in calls)


# ─── субтитры до конца песни ───

def test_last_subtitle_reaches_end_of_song():
    """Последняя строка тянется до конца песни.

    Прод 2026-09-11: текст пропал на 129-й секунде, музыка играла до
    130.8 — зритель четверть минуты смотрел клип без титров. Хвост
    последней строки дотягивается до конца картинки.
    """
    timings = [{"start": 0.0, "end": 10.0, "text": "первая"},
               {"start": 10.0, "end": 20.0, "text": "вторая"}]
    lines = subtitle_lines("первая\nвторая", scenes=10, timings=timings,
                           video_sec=130.8)
    assert lines[-1]["end"] == pytest.approx(130.8, abs=0.01)


def test_subtitle_stretch_does_not_touch_earlier_lines():
    """Тянется только последняя строка: остальные идут по пению."""
    timings = [{"start": 0.0, "end": 10.0, "text": "первая"},
               {"start": 10.0, "end": 20.0, "text": "вторая"}]
    lines = subtitle_lines("первая\nвторая", scenes=10, timings=timings,
                           video_sec=130.8)
    assert lines[0]["end"] == pytest.approx(10.0, abs=0.01)
