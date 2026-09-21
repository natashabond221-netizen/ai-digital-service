"""Автоудаление фотографий через 14 дней — обещание политики.

Политика на проде (frontend/landing/politika.html, раздел «Сколько мы
храним данные») обещает: «Фотографии — 14 дней после готовности клипа,
затем удаляются автоматически». До этих тестов обещание не выполнялось:

- `media/song_photo` чистилась по возрасту ФАЙЛА и через 7 дней, не 14;
- `media/clip/upload` не чистилась ВООБЩЕ — фото лежали вечно.

Расхождение политики с действительностью — это не мелочь: политика
опубликована, на неё ссылается оферта, и она подана в уведомлении в
Роскомнадзор.
"""
import time
from pathlib import Path

from backend.agents.content.factory import clip_job


def _файл(папка: Path, имя: str, возраст_дней: float) -> Path:
    """Кладёт файл с заданным возрастом."""
    папка.mkdir(parents=True, exist_ok=True)
    p = папка / имя
    p.write_bytes(b"\xff\xd8\xff")  # начало JPEG
    когда = time.time() - возраст_дней * 86400
    import os
    os.utime(p, (когда, когда))
    return p


def test_срок_хранения_четырнадцать_дней():
    """Политика обещает 14 дней — столько и должно быть в коде."""
    assert clip_job.PHOTO_RETENTION_DAYS == 14


def test_старое_фото_песни_стирается(tmp_path):
    старое = _файл(tmp_path, "старое.jpg", 15)
    свежее = _файл(tmp_path, "свежее.jpg", 13)

    clip_job.sanate_song_photos(photo_dir=tmp_path)

    assert not старое.exists(), "фото старше 14 дней стёрто"
    assert свежее.exists(), "фото моложе 14 дней осталось"


def test_загруженные_для_клипа_фото_тоже_стираются(tmp_path):
    """Главная дыра: media/clip/upload не чистилась вообще.

    Фотографии живых людей лежали там бессрочно при обещании удалить
    их через 14 дней.
    """
    старое = _файл(tmp_path, "старое.jpg", 20)
    свежее = _файл(tmp_path, "свежее.jpg", 3)

    убрано = clip_job.sanate_uploaded_photos(upload_dir=tmp_path)

    assert убрано == 1
    assert not старое.exists()
    assert свежее.exists()


def test_подпапки_не_трогаем(tmp_path):
    """Подпапка означала бы чужие данные — стирать их права нет."""
    чужая = tmp_path / "чужая_папка"
    _файл(чужая, "файл.jpg", 100)

    clip_job.sanate_uploaded_photos(upload_dir=tmp_path)

    assert (чужая / "файл.jpg").exists(), "вглубь не ходим"


def test_нет_папки_не_падаем(tmp_path):
    """Уборка не имеет права уронить старт сервиса."""
    assert clip_job.sanate_uploaded_photos(upload_dir=tmp_path / "нет") == 0


def test_уборка_зовётся_на_старте():
    """Обе уборки должны быть подключены к запуску сервиса.

    Иначе код есть, а фотографии всё равно лежат.
    """
    источник = Path("backend/main.py").read_text(encoding="utf-8")
    assert "sanate_song_photos()" in источник
    assert "sanate_uploaded_photos()" in источник
