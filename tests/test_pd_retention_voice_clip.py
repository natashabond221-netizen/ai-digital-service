"""ПДн не дольше обещанного: голоса гостей и папки прогонов клипа — 14 дней.

Аудит 02.10.2026: `media/factory/song_voice` не чистил никто, а папки
прогонов клипа (`media/factory/clip/<job_id>/` — копии фото, кэш сцен)
оставались навсегда, если задача не пережила рестарт: санация зависших
задач (`sanate_stale_clip_jobs`) фото не стирает. Готовый клип
(`clip/<job_id>.mp4`) — результат, его не трогаем.
"""
import os
import sys
import time
import uuid
from pathlib import Path

from backend.agents.content.factory import clip_job


def _старить(p: Path, дней: float) -> Path:
    когда = time.time() - дней * 86400
    os.utime(p, (когда, когда))
    return p


def _файл(папка: Path, имя: str, дней: float) -> Path:
    папка.mkdir(parents=True, exist_ok=True)
    p = папка / имя
    p.write_bytes(b"x")
    return _старить(p, дней)


def test_старый_голос_стирается_свежий_остаётся(tmp_path):
    старый = _файл(tmp_path, "a.mp3", 15)
    свежий = _файл(tmp_path, "b.webm", 13)
    assert clip_job.sanate_song_voices(voice_dir=tmp_path) == 1
    assert not старый.exists() and свежий.exists()


def test_старая_папка_прогона_стирается_целиком(tmp_path):
    run = tmp_path / str(uuid.uuid4())
    _файл(run, "photo_hero.jpg", 20)
    _файл(run / "scenes", "s1.mp4", 20)
    _старить(run / "scenes", 20)
    _старить(run, 20)
    assert clip_job.sanate_clip_run_dirs(clip_dir=tmp_path) == 1
    assert not run.exists()


def test_свежая_папка_прогона_и_готовый_клип_остаются(tmp_path):
    свежая = tmp_path / str(uuid.uuid4())
    _файл(свежая, "photo_hero.jpg", 1)
    клип = _файл(tmp_path, f"{uuid.uuid4()}.mp4", 60)
    upload = tmp_path / "upload"
    _файл(upload, "old.jpg", 60)
    _старить(upload, 60)
    чужая = tmp_path / "не-uuid"
    _файл(чужая, "x", 60)
    _старить(чужая, 60)

    assert clip_job.sanate_clip_run_dirs(clip_dir=tmp_path) == 0
    assert свежая.exists() and клип.exists()
    assert upload.exists(), "upload убирает своя санация, не эта"
    assert чужая.exists(), "не папка прогона — не наша"


def test_папка_со_старым_фото_стирается_даже_если_трогали_позже(tmp_path):
    """Возраст — по самому старому файлу: фото не живёт дольше срока."""
    run = tmp_path / str(uuid.uuid4())
    _файл(run, "photo_hero.jpg", 15)
    _файл(run, "late.txt", 1)
    assert clip_job.sanate_clip_run_dirs(clip_dir=tmp_path) == 1


def test_ежедневная_уборка_зовёт_новые_санации(monkeypatch):
    from scripts import sanate_photos
    called = []
    for name in ("sanate_song_photos", "sanate_uploaded_photos",
                 "sanate_song_voices", "sanate_clip_run_dirs"):
        monkeypatch.setattr(sanate_photos, name,
                            lambda *a, _n=name, **k: called.append(_n) or 0)
    monkeypatch.setattr(sys, "argv", ["sanate_photos"])
    assert sanate_photos.main() == 0
    assert {"sanate_song_voices", "sanate_clip_run_dirs"} <= set(called)


def test_политика_называет_голосовые_записи_со_сроком():
    html = (Path(__file__).parents[1] / "frontend/landing/politika.html"
            ).read_text(encoding="utf-8")
    раздел6 = html.split("6. Сколько мы храним данные")[1].split("<h2>")[0]
    assert "Голосовые записи" in раздел6
    assert "14 дней" in раздел6.split("Голосовые записи")[1][:300]
