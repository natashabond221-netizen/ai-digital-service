"""Переходы между сценами клипа.

Ревью Михаила 2026-08-13: между сюжетами хочется заметных переходов, а не
одинакового незаметного затухания на всех стыках.
"""
from backend.agents.content.factory import assembler as asm


def _cmd(n=4, transitions=None):
    """Собирает concat-команду на n сценах и отдаёт её одной строкой."""
    paths = [f"/m/{i}.mp4" for i in range(n)]
    durations = [15.0] * n
    cmd = asm.build_concat_cmd(paths, durations, "/m/out.mp4",
                               transitions=transitions)
    return " ".join(cmd)


def test_default_stays_plain_fade():
    """Без параметра — прежнее поведение: fade везде.

    build_concat_cmd делит контент-фабрика (рекламные ролики по нишам):
    менять её переходы молча нельзя.
    """
    flat = _cmd()

    assert "transition=fade" in flat
    assert "transition=slideleft" not in flat


def test_transitions_are_varied_when_asked():
    """Список переходов раскладывается по стыкам по кругу."""
    flat = _cmd(n=4, transitions=["fade", "slideleft", "circleopen"])

    assert "transition=fade" in flat
    assert "transition=slideleft" in flat
    assert "transition=circleopen" in flat


def test_transition_list_cycles_for_many_scenes():
    """Сцен больше, чем переходов — список идёт по кругу, а не падает.

    Под длинную песню сцен теперь до 16, а переходов в наборе меньше.
    """
    flat = _cmd(n=8, transitions=["fade", "slideleft"])

    assert flat.count("xfade=transition=") == 7, "переход на каждом стыке"


def test_empty_transition_list_falls_back_to_fade():
    """Пустой список не должен давать битую команду ffmpeg."""
    flat = _cmd(n=3, transitions=[])

    assert "transition=fade" in flat


def test_clip_uses_varied_transitions():
    """Клип реально просит свой набор переходов, а не остаётся на fade."""
    import asyncio
    from unittest.mock import AsyncMock, patch

    from backend.agents.content.factory import clip_pipeline as cp

    ran = []
    videos = [{"index": i, "path": f"http://v/{i}.mp4", "status": "done"}
              for i in range(3)]

    with patch.object(cp, "_run_ffmpeg", new=lambda cmd: ran.append(cmd)), \
         patch.object(cp, "_download", new=AsyncMock(side_effect=lambda u, d: d)):
        asyncio.run(cp.assemble_clip(videos, music_path="/m/song.mp3",
                                     lyrics="Строка", job_id="job-t"))

    flat = " ".join(" ".join(c) for c in ran)
    assert "transition=fadeblack" in flat or "transition=smoothleft" in flat


def test_clip_transitions_are_real_ffmpeg_names():
    """Каждое имя из набора — существующий xfade-переход.

    Опечатка уронила бы склейку на последнем шаге, уже ПОСЛЕ того как
    оплачены все сцены. Список сверен с `ffmpeg -h filter=xfade`.
    """
    from backend.agents.content.factory import media_config as cfg

    known = {"fade", "fadeblack", "fadewhite", "dissolve", "smoothleft",
             "smoothright", "smoothup", "smoothdown", "circleopen",
             "circleclose", "slideleft", "slideright", "wipeleft",
             "wiperight", "radial", "pixelize"}

    assert set(cfg.CLIP_TRANSITIONS) <= known
    assert cfg.CLIP_TRANSITIONS, "пустой набор вернёт клип к одинаковому fade"
