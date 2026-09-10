"""Уборка фото, загруженных на этапе песни.

Фото загружено в карточке героя, а клип может не собираться вообще —
тогда снимок живого человека остался бы на диске навсегда при обещании
«удаляем сразу после сборки». Убираем по возрасту той же санацией, что
чистит зависшие задачи на старте FastAPI.
"""
import os
import time

from backend.agents.content.factory.clip_job import sanate_song_photos


def _aged(path, days: float) -> None:
    """Отматывает время изменения файла на days суток назад."""
    old = time.time() - days * 86400
    os.utime(path, (old, old))


def test_old_photo_removed(tmp_path):
    """Снимок старше срока стирается."""
    p = tmp_path / "old.jpg"
    p.write_bytes(b"x")
    _aged(p, 10)
    assert sanate_song_photos(older_than_days=7, photo_dir=tmp_path) == 1
    assert not p.exists()


def test_fresh_photo_kept(tmp_path):
    """Свежий снимок не трогаем: человек ещё заполняет мастер."""
    p = tmp_path / "fresh.jpg"
    p.write_bytes(b"x")
    _aged(p, 1)
    assert sanate_song_photos(older_than_days=7, photo_dir=tmp_path) == 0
    assert p.exists()


def test_missing_dir_is_not_an_error(tmp_path):
    """Папки ещё нет (никто не грузил фото) — санация молча отдаёт 0."""
    assert sanate_song_photos(older_than_days=7,
                              photo_dir=tmp_path / "нет") == 0


def test_subdirs_are_not_touched(tmp_path):
    """Санация ходит только по файлам своей папки, вглубь не лезет."""
    sub = tmp_path / "sub"
    sub.mkdir()
    inner = sub / "keep.jpg"
    inner.write_bytes(b"x")
    _aged(inner, 30)
    _aged(sub, 30)
    assert sanate_song_photos(older_than_days=7, photo_dir=tmp_path) == 0
    assert inner.exists()
