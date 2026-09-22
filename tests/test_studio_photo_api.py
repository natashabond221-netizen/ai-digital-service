"""Загрузка фото на этапе песни: POST /studio/photo и подпись пути.

Фото человека грузится в карточке героя ДО того, как черновик песни вообще
создан (draft_id появляется только на экране текста), поэтому привязать
файл к черновику в момент загрузки невозможно. Защита от IDOR строится на
подписи: путь без верной подписи клип не примет.
"""
import io
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    """Клиент с временной папкой фото и секретом подписи."""
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    from backend.api import studio as studio_api
    monkeypatch.setattr(studio_api, "SONG_PHOTO_DIR", tmp_path / "song_photo")
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    from tests.conftest import впустить
    return впустить(TestClient(app), Session_)


def _img(fmt: str = "JPEG", size: tuple[int, int] = (512, 512)) -> bytes:
    """Картинка заданного формата и размера."""
    buf = io.BytesIO()
    mode = "RGB" if fmt in ("JPEG", "MPO") else "RGBA" if fmt == "PNG" else "RGB"
    Image.new(mode, size, (10, 20, 30)).save(buf, format=fmt)
    return buf.getvalue()


def _mpo() -> bytes:
    """Двухкадровый MPO — так айфон отдаёт HDR-снимок под именем .jpeg."""
    first, second = _img("JPEG"), _img("JPEG", (512, 512))
    # MPO это просто склейка JPEG-кадров: Pillow распознаёт формат по
    # второму SOI-маркеру. Собирать через Pillow нечем — он MPO не пишет.
    return first + second


@pytest.mark.parametrize("fmt, name, ext", [
    ("JPEG", "h.png", ".jpg"),    # имя врёт — расширение по содержимому
    ("PNG", "h.jpg", ".png"),
    ("WEBP", "h.jpg", ".webp"),
])
def test_photo_accepted_with_extension_by_content(client, tmp_path, fmt, name, ext):
    """JPEG/PNG/WEBP принимаются, расширение — по РЕАЛЬНОМУ содержимому."""
    r = client.post("/studio/photo",
                    files={"file": (name, _img(fmt), "image/jpeg")})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["photo_path"].endswith(ext)
    assert body["width"] == 512 and body["height"] == 512
    assert Path(body["photo_path"]).exists()


def test_mpo_from_iphone_saved_as_jpg(client):
    """MPO с айфона сохраняется как .jpg — регресс на инцидент 21.07.

    KIE определяет тип по имени файла и на «File type not supported»
    роняла клип на первой же загрузке.
    """
    r = client.post("/studio/photo",
                    files={"file": ("IMG_0001.jpeg", _mpo(), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert r.json()["photo_path"].endswith(".jpg")


def test_non_image_rejected(client):
    """Расширение .jpg не спасает: содержимое проверяется."""
    r = client.post("/studio/photo",
                    files={"file": ("h.jpg", b"MZ\x90\x00" * 100, "image/jpeg")})
    assert r.status_code == 400
    assert "изображение" in r.json()["detail"].lower()


def test_too_big_rejected(client):
    """Файл больше 10 МБ отбивается до разбора картинки."""
    r = client.post("/studio/photo",
                    files={"file": ("h.jpg", b"\xff" * (11 * 1024 * 1024),
                                    "image/jpeg")})
    assert r.status_code == 400
    assert "10 МБ" in r.json()["detail"]


def test_too_small_side_rejected(client):
    """Сторона меньше 256 px — лицо в кадре не удержится."""
    r = client.post("/studio/photo",
                    files={"file": ("h.jpg", _img("JPEG", (100, 100)),
                                    "image/jpeg")})
    assert r.status_code == 400
    assert "маленьк" in r.json()["detail"].lower()


def test_client_filename_never_reaches_path(client, tmp_path):
    """Имя от клиента в путь не попадает — обход каталога закрыт."""
    r = client.post("/studio/photo",
                    files={"file": ("../../../../etc/passwd.jpg", _img(),
                                    "image/jpeg")})
    assert r.status_code == 200, r.text
    saved = Path(r.json()["photo_path"])
    assert saved.parent == (tmp_path / "song_photo")
    assert "passwd" not in saved.name
    assert ".." not in saved.name


def test_response_carries_signature(client):
    """Ответ несёт подпись пути: без неё клип фото не примет."""
    body = client.post("/studio/photo",
                       files={"file": ("h.jpg", _img(), "image/jpeg")}).json()
    assert body.get("photo_sig"), "подпись обязана быть в ответе"
    from backend.core import clip_signing as cs
    assert cs.verify_song_photo_sig(body["photo_path"], body["photo_sig"])


def test_signature_of_other_photo_does_not_fit(client):
    """Подпись одного фото не открывает другое — перебор не даёт доступа."""
    a = client.post("/studio/photo",
                    files={"file": ("a.jpg", _img(), "image/jpeg")}).json()
    b = client.post("/studio/photo",
                    files={"file": ("b.jpg", _img(), "image/jpeg")}).json()
    from backend.core import clip_signing as cs
    assert cs.verify_song_photo_sig(b["photo_path"], a["photo_sig"]) is False


def test_portrait_endpoint_returns_phrase(client, monkeypatch):
    """POST /studio/photo/portrait отдаёт фразу о характере по фото."""
    from backend.api import studio as studio_api

    async def _fake(path, *, router, mood=""):
        assert mood == "тёплое"
        return "располагающий, с озорным взглядом"

    monkeypatch.setattr(studio_api, "describe_person", _fake)
    up = client.post("/studio/photo",
                     files={"file": ("h.jpg", _img(), "image/jpeg")}).json()
    r = client.post("/studio/photo/portrait",
                    json={"photo_path": up["photo_path"],
                          "photo_sig": up["photo_sig"], "mood": "тёплое"})
    assert r.status_code == 200, r.text
    assert r.json()["bio"] == "располагающий, с озорным взглядом"


def test_portrait_rejects_foreign_photo(client, tmp_path):
    """Чужой путь без подписи портрет не описывает — тот же щит, что у клипа."""
    victim = tmp_path / "song_photo" / "victim.jpg"
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_bytes(_img())
    r = client.post("/studio/photo/portrait",
                    json={"photo_path": str(victim), "photo_sig": "AAAA"})
    assert r.status_code == 400


def test_portrait_failure_gives_empty_bio(client, monkeypatch):
    """Сбой vision не роняет мастер: приходит пустая строка."""
    from backend.api import studio as studio_api

    async def _dead(path, *, router, mood=""):
        return ""

    monkeypatch.setattr(studio_api, "describe_person", _dead)
    up = client.post("/studio/photo",
                     files={"file": ("h.jpg", _img(), "image/jpeg")}).json()
    r = client.post("/studio/photo/portrait",
                    json={"photo_path": up["photo_path"],
                          "photo_sig": up["photo_sig"]})
    assert r.status_code == 200
    assert r.json()["bio"] == ""
