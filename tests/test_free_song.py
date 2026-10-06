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


# --- 2. Вход через VK ID: одна бесплатная песня на аккаунт ВК --------------
#
# Решение Михаила 06.10 (третья редакция): без проверки личности бесплатную
# песню брали заново из окна инкогнито. Теперь вход только через VK ID:
# стабильный user_id ВКонтакте — одна песня на человека. Почту, если VK её
# не отдал, спрашиваем перед оплатой (POST /auth/email).

from unittest.mock import AsyncMock  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from backend.db.models import SongDraft, User  # noqa: E402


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
    from backend.core.settings import settings
    from backend.main import app
    from backend.services import vkid

    def _db():
        s = Session_()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(settings, "vkid_client_id", "54807084")
    monkeypatch.setattr(settings, "vkid_service_token", "svc")
    sent = AsyncMock(return_value=True)
    monkeypatch.setattr(auth_api, "send_access_email", sent)
    monkeypatch.setattr(auth_api, "has_mx_record", lambda e: True)
    # Что «ответит» VK: user_id и почта задаются тестом через c.vk.
    profile = {"user_id": 101, "email": "", "first_name": "Тоня"}
    monkeypatch.setattr(vkid, "exchange", AsyncMock(
        side_effect=lambda **kw: {"access_token": "at",
                                  "user_id": profile["user_id"]}))
    monkeypatch.setattr(vkid, "user_info", AsyncMock(
        side_effect=lambda token: dict(profile)))
    app.dependency_overrides[leads_api.get_db] = _db
    with TestClient(app) as c:
        c.db, c.sent, c.vk = Session_, sent, profile
        yield c
    app.dependency_overrides.clear()


CONSENT = "oferta=1&pd=1&cross_border=1"


def _vk_login(c, vk_id=101, email=""):
    """Человек нажал «Войти с VK ID», VK вернул его обратно с кодом."""
    c.cookies.clear()
    c.vk.update(user_id=vk_id, email=email)
    r = c.get(f"/auth/vk/start?{CONSENT}", follow_redirects=False)
    assert r.status_code in (302, 303, 307), r.text
    state = parse_qs(urlparse(r.headers["location"]).query)["state"][0]
    return c.get(f"/auth/vk/callback?code=c1&device_id=d1&state={state}",
                 follow_redirects=False)


def _where(r):
    return urlparse(r.headers["location"])


def test_start_sends_to_vk_with_pkce(client):
    r = client.get(f"/auth/vk/start?{CONSENT}", follow_redirects=False)

    url = _where(r)
    q = parse_qs(url.query)
    assert url.netloc == "id.vk.ru" and url.path == "/authorize"
    assert q["client_id"] == ["54807084"]
    assert q["code_challenge_method"] == ["S256"]
    assert len(q["state"][0]) >= 32, "VK требует state не короче 32"
    assert q["redirect_uri"] == [
        "https://studio.aidigitalservice.ru/auth/vk/callback"]


def test_start_without_consents_returns_to_landing(client):
    r = client.get("/auth/vk/start?oferta=1&pd=1", follow_redirects=False)

    assert parse_qs(_where(r).query)["free"] == ["consent"]


def test_first_vk_login_opens_free_song(client):
    r = _vk_login(client, vk_id=101, email="Mama@Example.ru")

    assert _where(r).path == "/app/"
    assert "studio_session" in r.cookies
    db = client.db()
    user = db.query(User).one()
    assert user.vk_user_id == 101
    assert user.email == "mama@example.ru", "почту дал VK — спрашивать не надо"
    assert db.get(Subscriber, user.subscriber_id).tariff == "free"
    assert user.consent_pd_at is not None


def test_same_vk_account_never_gets_second_free_song(client):
    """Инкогнито, другой браузер, другой телефон — аккаунт ВК тот же."""
    _vk_login(client, vk_id=101)
    r = _vk_login(client, vk_id=101)

    assert "studio_session" in r.cookies, "просто вход"
    db = client.db()
    assert db.query(User).count() == 1
    assert db.query(Subscriber).one().songs_limit == 1


def test_vk_without_email_gets_service_address(client):
    _vk_login(client, vk_id=202, email="")

    assert access.is_anonymous(client.db().query(User).one())


def test_vk_email_of_paid_customer_links_without_downgrade(client):
    db = client.db()
    access.grant_access(db, email="buyer@ex.ru", name="", tariff="bundle",
                        consents=CONSENTS)
    db.close()

    _vk_login(client, vk_id=303, email="buyer@ex.ru")

    db = client.db()
    assert db.query(User).count() == 1
    assert db.query(User).one().vk_user_id == 303
    assert db.query(Subscriber).one().tariff == "bundle"


def test_bad_state_is_refused(client):
    client.get(f"/auth/vk/start?{CONSENT}", follow_redirects=False)
    r = client.get("/auth/vk/callback?code=c&device_id=d&state=" + "x" * 40,
                   follow_redirects=False)

    assert parse_qs(_where(r).query)["free"] == ["vk_error"]
    assert client.db().query(User).count() == 0


def test_vk_failure_returns_to_landing(client, monkeypatch):
    from backend.services import vkid
    monkeypatch.setattr(vkid, "exchange",
                        AsyncMock(side_effect=vkid.VkIdError("down")))

    r = _vk_login(client)

    assert parse_qs(_where(r).query)["free"] == ["vk_error"]


def test_daily_cap_of_free_songs(client, monkeypatch):
    """Потолок бесплатных песен в сутки на весь сервис — 50 (решение 06.10)."""
    from backend.api import auth as auth_api
    monkeypatch.setattr(auth_api, "FREE_SONGS_DAILY", 2)
    _vk_login(client, vk_id=1)
    _vk_login(client, vk_id=2)

    r = _vk_login(client, vk_id=3)

    assert parse_qs(_where(r).query)["free"] == ["closed"]
    assert client.db().query(User).count() == 2


def test_anonymous_free_start_is_gone(client):
    """Вход без проверки личности закрыт — иначе обход через инкогнито."""
    r = client.post("/auth/free", json={"consent_pd": True,
                                        "consent_cross_border": True})

    assert r.status_code in (404, 405)


def test_not_configured_vk_keeps_door_closed(client, monkeypatch):
    from backend.core.settings import settings
    monkeypatch.setattr(settings, "vkid_client_id", "")

    r = client.get(f"/auth/vk/start?{CONSENT}", follow_redirects=False)

    assert parse_qs(_where(r).query)["free"] == ["off"]


def _email(c, email):
    return c.post("/auth/email", json={"email": email})


def test_email_is_attached_when_vk_gave_none(client):
    _vk_login(client, vk_id=202)

    r = _email(client, "Mama@Example.ru")

    assert r.status_code == 200 and r.json()["status"] == "attached"
    assert client.db().query(User).one().email == "mama@example.ru"
    assert client.sent.await_args.kwargs["tariff"] == "saved"


def test_foreign_email_never_logs_into_that_account(client):
    """Чужая почта не даёт входа: песня уходит владельцу, вход — по письму."""
    db = client.db()
    owner, _ = access.grant_access(db, email="buyer@example.ru", name="",
                                   tariff="bundle", consents=CONSENTS)
    db.close()
    _vk_login(client, vk_id=404)
    db = client.db()
    anon_sub = db.query(User).filter(User.id != owner.id).one().subscriber_id
    db.add(SongDraft(event="юбилей", genre="поп", subscriber_id=anon_sub))
    db.commit()
    db.close()

    r = _email(client, "buyer@example.ru")

    assert r.json()["status"] == "sent_link"
    assert client.get("/auth/me").json()["tariff"] == "free"
    assert client.db().query(SongDraft).one().subscriber_id == owner.subscriber_id


def test_dead_mail_domain_refused(client, monkeypatch):
    from backend.api import auth as auth_api
    _vk_login(client, vk_id=505)
    monkeypatch.setattr(auth_api, "has_mx_record", lambda e: False)

    assert _email(client, "x@dead.zz").status_code == 400


def test_one_mailbox_is_not_bombed(client):
    """Чужую почту не завалить письмами: три на ящик в сутки."""
    codes = []
    for i in range(4):
        _vk_login(client, vk_id=600 + i)
        codes.append(_email(client, "victim@ex.ru").status_code)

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


# --- 5. Потолки нейросети для бесплатных -------------------------------------

def test_free_account_gets_five_lyrics_a_day_paid_keeps_thirty(db):
    """Бесплатному — 5 текстов в сутки: выбрать хватает, перебирать незачем."""
    from fastapi import HTTPException

    from backend.api.studio import потолок_llm

    def spent(tariff, email):
        user, _ = access.grant_access(db, email=email, name="", tariff=tariff,
                                      consents=CONSENTS)
        sub = db.get(Subscriber, user.subscriber_id)
        n = 0
        while n < 40:
            try:
                потолок_llm(db, "lyrics", sub)
            except HTTPException:
                break
            n += 1
        return n

    assert spent("free", "f@b.ru") == 5
    assert spent("song", "p@b.ru") == 30
