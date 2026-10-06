"""Бесплатная песня с голосовой меткой — решение Михаила 06.10.2026.

Человек с лендинга оставляет почту, получает ссылку входа и делает ОДНУ
песню бесплатно. Слушать может целиком, но поверх звучит метка «Studio
Digital»; чистый файл — после оплаты. Оплата 490 той же почтой даёт
чистую версию и ещё одну песню — обычный тариф song.
"""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core import access, quotas
from backend.db.models import Base, Subscriber

CONSENTS = {"oferta": True, "pd": True, "cross_border": True}


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, expire_on_commit=False)()
    yield s
    s.close()


# --- 1. Тариф free ----------------------------------------------------------

def test_free_gives_one_song_and_no_clip(db):
    """Бесплатно — одна песня; клип бесплатно не раздаём (306 ₽ себестоимости)."""
    user, _ = access.grant_access(db, email="a@b.ru", name="", tariff="free",
                                  consents=CONSENTS)
    sub = db.get(Subscriber, user.subscriber_id)

    assert (sub.tariff, sub.songs_limit, sub.clips_limit) == ("free", 1, 0)
    assert sub.expires_at is None, "бесплатная песня не сгорает"
    assert quotas.is_one_off(sub)


def test_paying_song_over_free_unlocks_and_adds_one_more(db):
    """Оплата 490 после бесплатной: тариф платный, песен стало две."""
    user, _ = access.grant_access(db, email="a@b.ru", name="", tariff="free",
                                  consents=CONSENTS)
    access.grant_access(db, email="a@b.ru", name="", tariff="song",
                        consents=CONSENTS)
    sub = db.get(Subscriber, user.subscriber_id)

    assert sub.tariff == "song"
    assert sub.songs_limit == 2
    assert not access.is_free(sub)


def test_is_free_only_for_free_tariff(db):
    user, _ = access.grant_access(db, email="a@b.ru", name="", tariff="free",
                                  consents=CONSENTS)
    sub = db.get(Subscriber, user.subscriber_id)

    assert access.is_free(sub)
    assert not access.is_free(None), "общий код — свои, метка не нужна"


# --- 2. POST /auth/free -----------------------------------------------------

from unittest.mock import AsyncMock, patch  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from backend.db.models import LoginToken, User  # noqa: E402


@pytest.fixture()
def client(monkeypatch):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.api import auth as auth_api
    from backend.api import leads as leads_api
    from backend.main import app

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(auth_api, "send_access_email", sent)
    monkeypatch.setattr(auth_api, "has_mx_record", lambda e: True)
    app.dependency_overrides[leads_api.get_db] = _db
    with TestClient(app) as c:
        c.db = Session_
        c.sent = sent
        yield c
    app.dependency_overrides.clear()


FORM = {"email": "Mama@Example.ru", "name": "Тоня", "consent_oferta": True,
        "consent_pd": True, "consent_cross_border": True}


def test_free_signup_creates_free_account_and_mails_link(client):
    r = client.post("/auth/free", json=FORM)

    assert r.status_code == 200, r.text
    db = client.db()
    user = db.query(User).one()
    assert user.email == "mama@example.ru"
    assert db.get(Subscriber, user.subscriber_id).tariff == "free"
    assert user.consent_pd_at is not None
    kw = client.sent.await_args.kwargs
    assert kw["tariff"] == "free" and "/auth/enter?token=" in kw["link"]


def test_free_signup_needs_both_data_consents(client):
    """Без согласий на ПД и на передачу за рубеж — ни строки в базе."""
    r = client.post("/auth/free", json={**FORM, "consent_cross_border": False})

    assert r.status_code == 400
    assert client.db().query(User).count() == 0
    client.sent.assert_not_awaited()


def test_dead_mail_domain_is_refused(client, monkeypatch):
    from backend.api import auth as auth_api
    monkeypatch.setattr(auth_api, "has_mx_record", lambda e: False)

    r = client.post("/auth/free", json=FORM)

    assert r.status_code == 400
    assert client.db().query(User).count() == 0


def test_second_free_signup_only_resends_link(client):
    """Та же почта второй раз — новая ссылка, но не вторая бесплатная песня."""
    client.post("/auth/free", json=FORM)
    r = client.post("/auth/free", json=FORM)

    assert r.status_code == 200
    db = client.db()
    sub = db.query(Subscriber).one()
    assert sub.songs_limit == 1
    assert db.query(LoginToken).count() == 2
    assert client.sent.await_args.kwargs["tariff"] == "login"


def test_paid_customer_is_not_downgraded_to_free(client):
    db = client.db()
    access.grant_access(db, email="mama@example.ru", name="", tariff="bundle",
                        consents=CONSENTS)
    db.close()

    client.post("/auth/free", json=FORM)

    assert client.db().query(Subscriber).one().tariff == "bundle"


def test_daily_cap_of_free_songs(client, monkeypatch):
    """Потолок бесплатных песен в сутки на весь сервис — 50 (решение 06.10)."""
    from backend.api import auth as auth_api
    monkeypatch.setattr(auth_api, "FREE_SONGS_DAILY", 2)
    monkeypatch.setattr(auth_api, "FREE_PER_IP_DAILY", 100)
    for i in range(2):
        assert client.post("/auth/free", json={
            **FORM, "email": f"u{i}@ex.ru"}).status_code == 200

    r = client.post("/auth/free", json={**FORM, "email": "late@ex.ru"})

    assert r.status_code == 429
    assert "завтра" in r.json()["detail"]


def test_one_ip_cannot_flood(client):
    """С одного адреса — не больше трёх заявок в сутки."""
    codes = [client.post("/auth/free", json={**FORM, "email": f"x{i}@ex.ru"}
                         ).status_code for i in range(4)]

    assert codes == [200, 200, 200, 429]


def test_one_mailbox_is_not_bombed(client, monkeypatch):
    """Чужую почту не завалить ссылками: на один адрес — три письма в сутки."""
    from backend.api import auth as auth_api
    monkeypatch.setattr(auth_api, "FREE_PER_IP_DAILY", 100)
    codes = [client.post("/auth/free", json=FORM).status_code
             for _ in range(4)]

    assert codes == [200, 200, 200, 429]


# --- 3. Голосовая метка -----------------------------------------------------

import shutil  # noqa: E402
import subprocess  # noqa: E402

from backend.agents.content.factory import song_watermark as wm  # noqa: E402


def _tone(path, sec, freq):
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    f"sine=frequency={freq}:duration={sec}", str(path)],
                   check=True)


def test_tag_times_start_early_and_repeat_through_song():
    """Метка звучит в начале и дальше через равные промежутки до конца."""
    assert wm.tag_times(100.0) == [8.0, 33.0, 58.0, 83.0]
    assert wm.tag_times(5.0) == [], "короче первой метки — меток нет"


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="нужен ffmpeg")
def test_watermarked_copy_is_made_once_and_keeps_length(tmp_path, monkeypatch):
    track, tag = tmp_path / "song.mp3", tmp_path / "tag.mp3"
    _tone(track, 40, 440)
    _tone(tag, 1.5, 880)
    monkeypatch.setattr(wm, "TAG_PATH", tag)
    monkeypatch.setattr(wm, "WM_DIR", tmp_path / "wm")

    out = wm.ensure_watermarked(str(track))
    again = wm.ensure_watermarked(str(track))

    assert out == again and out != str(track)
    assert abs(wm.probe_sec(out) - 40.0) < 0.5
    assert track.read_bytes() != open(out, "rb").read()


# --- 4. Отдача звука: free — с меткой, оплатившим — чистый ------------------

from backend.db.models import SongDraft  # noqa: E402


@pytest.fixture()
def studio(monkeypatch, tmp_path):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    monkeypatch.setattr(sm, "get_session", Session_, raising=False)
    from backend.api import leads as leads_api
    from backend.api import studio as studio_api
    from backend.main import app

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    clean = tmp_path / "clean.mp3"
    clean.write_bytes(b"CLEAN")
    marked = tmp_path / "marked.mp3"
    marked.write_bytes(b"MARKED")
    monkeypatch.setattr(studio_api, "ensure_watermarked",
                        lambda p: str(marked))
    app.dependency_overrides[leads_api.get_db] = _db
    app.dependency_overrides[studio_api.get_db] = _db
    with TestClient(app) as c:
        c.db, c.clean = Session_, str(clean)
        yield c
    app.dependency_overrides.clear()


def _song_of(c, tariff):
    """Человек с тарифом и его готовая песня; возвращает (cookie, draft_id)."""
    db = c.db()
    user, token = access.grant_access(db, email=f"{tariff}@b.ru", name="",
                                      tariff=tariff, consents=CONSENTS)
    d = SongDraft(event="юбилей", genre="поп", title="Маме",
                  track_path=c.clean, subscriber_id=user.subscriber_id)
    db.add(d)
    db.commit()
    did = str(d.id)
    db.close()
    r = c.get(f"/auth/enter?token={token}", follow_redirects=False)
    return r.cookies["studio_session"], did


def _audio(c, cookie, did, query=""):
    return c.get(f"/studio/song/{did}/audio{query}",
                 headers={"Cookie": f"studio_session={cookie}"})


def test_free_listener_hears_only_watermarked_copy(studio):
    cookie, did = _song_of(studio, "free")

    r = _audio(studio, cookie, did)

    assert r.status_code == 200
    assert r.content == b"MARKED"


def test_free_listener_cannot_download_clean(studio):
    cookie, did = _song_of(studio, "free")

    r = _audio(studio, cookie, did, "?download=1")

    assert r.status_code == 402


def test_paid_listener_gets_clean_file_and_download_name(studio):
    cookie, did = _song_of(studio, "song")

    r = _audio(studio, cookie, did, "?download=1")

    assert r.status_code == 200 and r.content == b"CLEAN"
    assert "attachment" in r.headers["content-disposition"]


def test_watermark_failure_never_leaks_clean_file(studio, monkeypatch):
    from backend.api import studio as studio_api

    def boom(p):
        raise RuntimeError("ffmpeg")

    monkeypatch.setattr(studio_api, "ensure_watermarked", boom)
    cookie, did = _song_of(studio, "free")

    r = _audio(studio, cookie, did)

    assert r.status_code == 503 and b"CLEAN" not in r.content


def test_audio_needs_login(studio):
    _, did = _song_of(studio, "song")
    studio.cookies.clear()  # клиент запомнил cookie после входа

    assert studio.get(f"/studio/song/{did}/audio").status_code == 401


def test_song_files_are_closed_in_open_media():
    """Чистые песни больше не раздаются по прямой ссылке /media/…"""
    from backend.main import MEDIA_CLOSED

    assert "factory/song/" in MEDIA_CLOSED
    assert "factory/song_wm/" in MEDIA_CLOSED
