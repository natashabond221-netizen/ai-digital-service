"""Гонки квоты: два параллельных запроса не проходят оба.

Аудит 02.10.2026: проверка «сколько потрачено» и запись расхода шли без
блокировки — два одновременных запуска при остатке 1 проходили оба.
Лечение — блокировка строки подписчика (`SELECT … FOR NO KEY UPDATE`) до
подсчёта и до записи расхода, плюс частичный уникальный индекс на живую
задачу песни (как у клипа).

⚠ SQLite блокировок строк не умеет (FOR UPDATE он молча выбрасывает),
поэтому здесь проверяется то, что проверяется честно: что блокировка
берётся, берётся ДО подсчёта и не отпускается коммитом до записи расхода.
Настоящая параллельность проверена отдельно на живом PostgreSQL (см.
отчёт ветки fix/security-wave2).
"""
import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, event
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as OrmSession
from sqlalchemy.pool import StaticPool

from backend.core import access, quotas
from backend.db.models import Base, SongDraft, SongJob, Subscriber

CONSENTS = {"oferta": True, "pd": True, "cross_border": True}


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.db import session as sm
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_, raising=False)
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    from backend.main import app
    with TestClient(app) as c:
        c._sf = Session_
        yield c


def _войти(client, tariff="bundle") -> uuid.UUID:
    db = client._sf()
    user, token = access.grant_access(db, email="a@b.ru", name="И",
                                      tariff=tariff, consents=CONSENTS)
    sid = user.subscriber_id
    client.cookies.set("studio_session", access.redeem_login_token(db, token))
    db.close()
    return sid


def _черновик(client, sid=None, track=None) -> str:
    db = client._sf()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], subscriber_id=sid, track_path=track)
    db.add(d)
    db.commit()
    did = str(d.id)
    db.close()
    return did


@pytest.fixture()
def журнал(monkeypatch):
    """Записывает порядок: блокировка, подсчёт, вставка, коммит."""
    events: list[str] = []
    real_lock = quotas.lock_subscriber

    def lock(db, sub):
        events.append("lock")
        return real_lock(db, sub)

    monkeypatch.setattr(quotas, "lock_subscriber", lock)
    for name in ("songs_used", "clips_used"):
        real = getattr(quotas, name)
        monkeypatch.setattr(quotas, name,
                            lambda *a, _r=real, **k: (events.append("count"),
                                                      _r(*a, **k))[1])

    def on_commit(_session):
        events.append("commit")

    event.listen(OrmSession, "after_commit", on_commit)
    yield events
    event.remove(OrmSession, "after_commit", on_commit)


def test_блокировка_не_мешает_внешним_ключам():
    """FOR NO KEY UPDATE, а не FOR UPDATE.

    Задача клипа вставляется ДРУГОЙ сессией и ссылается на подписчика
    внешним ключом; проверка ключа берёт KEY SHARE, а FOR UPDATE с ним
    конфликтует — запрос ждал бы сам себя вечно.
    """
    db = MagicMock()
    quotas.lock_subscriber(db, Subscriber(id=uuid.uuid4()))
    stmt = db.execute.call_args.args[0]
    sql = str(stmt.compile(dialect=postgresql.dialect()))
    assert "FOR NO KEY UPDATE" in sql


def test_песня_блокировка_до_подсчёта_и_до_записи_расхода(client, журнал):
    _войти(client, "song")
    did = _черновик(client)
    журнал.clear()
    with patch("backend.api.studio.create_song_job",
               side_effect=lambda d: (журнал.append("job"), "job-1")[1]), \
         patch("backend.api.studio.run_song_job"):
        r = client.post(f"/studio/song/{did}/generate", json={})
    assert r.status_code == 200, r.text
    i = журнал.index("lock")
    assert журнал[i:i + 3] == ["lock", "count", "commit"], \
        f"между блокировкой и записью расхода был коммит: {журнал}"
    db = client._sf()
    assert db.get(SongDraft, uuid.UUID(did)).subscriber_id is not None


def test_клип_блокировка_держится_до_вставки_задачи(client, журнал):
    sid = _войти(client, "bundle")
    did = _черновик(client, sid=sid)
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (1, 2, 3)).save(buf, format="JPEG")
    журнал.clear()
    with patch("backend.api.clip.create_clip_job",
               side_effect=lambda *a, **k: (журнал.append("job"), str(uuid.uuid4()))[1]), \
         patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        r = client.post(f"/clip/{did}/start",
                        files={"photos": ("h.jpg", buf.getvalue(), "image/jpeg")},
                        data={"contact": "@m", "contact_kind": "telegram",
                              "consent": "true",
                              "roles": json.dumps([{"role": "hero", "ord": 0}])})
    assert r.status_code == 200, r.text
    i = журнал.index("lock")
    tail = журнал[i:]
    assert tail[:2] == ["lock", "count"]
    assert "commit" in tail and tail.index("job") < tail.index("commit"), \
        f"блокировка отпущена до вставки задачи: {журнал}"


def test_живая_задача_песни_одна_на_черновик(client):
    """Частичный уникальный индекс: вторая running-задача — IntegrityError."""
    did = uuid.UUID(_черновик(client))
    db = client._sf()
    db.add(SongJob(status="running", draft_id=did, stage="queued"))
    db.commit()
    db.add(SongJob(status="running", draft_id=did, stage="queued"))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
    db.add(SongJob(status="failed", draft_id=did, stage="failed"))
    db.commit()  # упавшие повтору не мешают


def test_проигравший_гонку_песни_получает_задачу_победителя(client):
    _войти(client, "song")
    did = _черновик(client)
    from backend.agents.content.factory import song_job
    winner: dict = {}

    def race(draft_id):
        # Параллельный запрос успел вставить живую задачу между проверкой
        # идемпотентности и нашей вставкой.
        winner["id"] = song_job.create_song_job(draft_id,
                                                session_factory=client._sf)
        return song_job.create_song_job(draft_id, session_factory=client._sf)

    with patch("backend.api.studio.create_song_job", side_effect=race), \
         patch("backend.api.studio.run_song_job") as run:
        r = client.post(f"/studio/song/{did}/generate", json={})
    assert r.status_code == 200, r.text
    assert r.json()["job_id"] == winner["id"]
    run.assert_not_called()


# ─── обложка: компенсирующая заявка вместо блокировки ───

def _kie_ok(monkeypatch, tmp_path):
    from backend.api import studio as st
    monkeypatch.setattr(st, "COVER_DIR", tmp_path)
    monkeypatch.setenv("KIE_API_KEY", "test")
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), "teal").save(buf, format="PNG")
    resp = MagicMock(content=buf.getvalue())
    http = AsyncMock()
    http.get = AsyncMock(return_value=resp)
    http.__aenter__ = AsyncMock(return_value=http)
    http.__aexit__ = AsyncMock(return_value=False)
    return (patch.object(st.KieClient, "create_and_wait",
                         new=AsyncMock(return_value=("http://kie/c.png", "t"))),
            patch.object(st.httpx, "AsyncClient", return_value=http))


def test_обложка_в_работе_вторую_не_покупаем(client, monkeypatch, tmp_path):
    sid = _войти(client, "song")
    did = _черновик(client, sid=sid, track="/m/a.mp3")
    db = client._sf()
    db.get(SongDraft, uuid.UUID(did)).cover_claimed_at = datetime.now(timezone.utc)
    db.commit()
    kie, http = _kie_ok(monkeypatch, tmp_path)
    with kie as kie_mock, http:
        r = client.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 409
    assert kie_mock.await_count == 0


def test_зависшая_заявка_обложки_не_блокирует_навсегда(client, monkeypatch, tmp_path):
    sid = _войти(client, "song")
    did = _черновик(client, sid=sid, track="/m/a.mp3")
    db = client._sf()
    db.get(SongDraft, uuid.UUID(did)).cover_claimed_at = (
        datetime.now(timezone.utc) - timedelta(hours=1))
    db.commit()
    kie, http = _kie_ok(monkeypatch, tmp_path)
    with kie, http:
        r = client.post(f"/studio/song/{did}/cover", json={})
    assert r.status_code == 200, r.text


def test_упавшая_обложка_снимает_заявку(client, monkeypatch, tmp_path):
    sid = _войти(client, "song")
    did = _черновик(client, sid=sid, track="/m/a.mp3")
    from backend.api import studio as st
    monkeypatch.setenv("KIE_API_KEY", "test")
    with patch.object(st.KieClient, "create_and_wait",
                      new=AsyncMock(side_effect=RuntimeError("упал"))):
        assert client.post(f"/studio/song/{did}/cover", json={}).status_code == 502
    db = client._sf()
    assert db.get(SongDraft, uuid.UUID(did)).cover_claimed_at is None
