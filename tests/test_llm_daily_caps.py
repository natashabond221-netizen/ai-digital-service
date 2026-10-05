"""Суточный потолок LLM-ручек Studio на подписчика и на общий код.

Аудит 02.10.2026: текст песни, портрет, распознавание голоса и помощник
конкурсов звали LLM без счёта — вошедший (или узнавший общий код) мог
жечь токены циклом. Счёт в БД (`usage_events`), а не в памяти: воркеров
четыре, и словарь у каждого свой.
"""
import io
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.core import access, usage
from backend.db.models import Base, UsageEvent

CONSENTS = {"oferta": True, "pd": True, "cross_border": True}
LYRICS = {"event": "юбилей", "genre": "pop", "mood": "тёплое"}


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    from backend.db import session as sm
    from backend.api import studio as studio_api
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    monkeypatch.setattr(studio_api, "SONG_PHOTO_DIR", tmp_path / "song_photo")
    monkeypatch.setattr(studio_api.cfg, "MEDIA_DIR", tmp_path)
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    from backend.main import app
    with TestClient(app) as c:
        c._sf = Session_
        yield c


def _войти(client, tariff="host", email="a@b.ru"):
    db = client._sf()
    _, token = access.grant_access(db, email=email, name="И", tariff=tariff,
                                   consents=CONSENTS)
    client.cookies.set("studio_session", access.redeem_login_token(db, token))
    db.close()


def _lyrics_ok():
    return patch("backend.api.studio.song_lyrics_node",
                 new=AsyncMock(return_value={"lyrics": "текст", "title": "Т"}))


def test_текст_песни_упирается_в_суточный_потолок(client, monkeypatch):
    monkeypatch.setitem(usage.DAILY_LIMITS, "lyrics", 2)
    _войти(client)
    with _lyrics_ok() as node:
        codes = [client.post("/studio/song/lyrics", json=LYRICS).status_code
                 for _ in range(3)]
    assert codes == [200, 200, 429]
    assert node.await_count == 2, "за потолком LLM не зовётся"


def test_свой_текст_потолок_не_тратит(client, monkeypatch):
    monkeypatch.setitem(usage.DAILY_LIMITS, "lyrics", 1)
    _войти(client)
    body = {**LYRICS, "own_lyrics": True, "lyrics": "мой текст"}
    for _ in range(3):
        assert client.post("/studio/song/lyrics", json=body).status_code == 200


def test_потолок_личный(client, monkeypatch):
    monkeypatch.setitem(usage.DAILY_LIMITS, "lyrics", 1)
    _войти(client, email="a@b.ru")
    with _lyrics_ok():
        assert client.post("/studio/song/lyrics", json=LYRICS).status_code == 200
        _войти(client, email="c@d.ru")
        assert client.post("/studio/song/lyrics", json=LYRICS).status_code == 200


def test_общий_код_держит_свой_общий_потолок(client, monkeypatch):
    """Код мог утечь: у входа без подписчика общий счёт на все ручки."""
    monkeypatch.setattr(usage, "SHARED_DAILY_LIMIT", 2)
    with _lyrics_ok():
        codes = [client.post("/studio/song/lyrics?invite=letmein",
                             json=LYRICS).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_счёт_лежит_в_бд(client, monkeypatch):
    _войти(client)
    with _lyrics_ok():
        client.post("/studio/song/lyrics", json=LYRICS)
    db = client._sf()
    assert db.query(UsageEvent).filter_by(kind="lyrics").count() == 1


def _img() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (10, 20, 30)).save(buf, format="JPEG")
    return buf.getvalue()


def test_портрет_упирается_в_потолок(client, monkeypatch):
    from backend.api import studio as st
    monkeypatch.setitem(usage.DAILY_LIMITS, "portrait", 1)
    monkeypatch.setattr(st, "describe_person", AsyncMock(return_value="добрый"))
    _войти(client)
    up = client.post("/studio/photo",
                     files={"file": ("h.jpg", _img(), "image/jpeg")}).json()
    body = {"photo_path": up["photo_path"], "photo_sig": up["photo_sig"]}
    assert client.post("/studio/photo/portrait", json=body).status_code == 200
    assert client.post("/studio/photo/portrait", json=body).status_code == 429


def test_голос_крупнее_потолка_размера_отбивается(client, monkeypatch):
    from backend.api import studio as st
    monkeypatch.setattr(st, "STT_MAX_BYTES", 1000)
    _войти(client)
    with patch.object(st, "transcribe") as tr:
        r = client.post("/studio/stt",
                        files={"file": ("v.webm", b"x" * 1001, "audio/webm")})
    assert r.status_code == 413
    tr.assert_not_called()


def test_голос_упирается_в_потолок_и_не_держит_цикл(client, monkeypatch):
    """ffmpeg и whisper синхронные — уходят в пул потоков, не в event loop."""
    from backend.api import studio as st
    monkeypatch.setitem(usage.DAILY_LIMITS, "stt", 1)
    pooled: list[str] = []
    real_pool = st.run_in_threadpool

    async def spy(fn, *a, **k):
        pooled.append(fn.__name__)
        return await real_pool(fn, *a, **k)

    monkeypatch.setattr(st, "run_in_threadpool", spy)
    monkeypatch.setattr(st, "_to_mp3", lambda src: src)
    monkeypatch.setattr(st, "transcribe", lambda p: "привет")
    _войти(client)
    f = {"file": ("v.webm", b"x" * 10, "audio/webm")}
    assert client.post("/studio/stt", files=f).status_code == 200
    assert pooled == ["<lambda>", "<lambda>"]
    assert client.post("/studio/stt", files=f).status_code == 429


def test_помощник_конкурсов_упирается_в_потолок(client, monkeypatch):
    monkeypatch.setitem(usage.DAILY_LIMITS, "contest_ask", 1)
    _войти(client, tariff="host")
    body = {"messages": [{"role": "user", "content": "как начать?"}]}
    with patch("backend.api.contests.ask_node",
               new=AsyncMock(return_value="так")) as node:
        assert client.post("/studio/contests/ask", json=body).status_code == 200
        assert client.post("/studio/contests/ask", json=body).status_code == 429
    assert node.await_count == 1


def test_помощник_конкурсов_ограничивает_суммарный_размер(client):
    _войти(client, tariff="host")
    body = {"messages": [{"role": "user", "content": "я" * 4000}] * 10}
    with patch("backend.api.contests.ask_node",
               new=AsyncMock(return_value="так")) as node:
        r = client.post("/studio/contests/ask", json=body)
    assert r.status_code == 422
    node.assert_not_awaited()
