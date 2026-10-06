"""Доступ: истёкший пакет ничего не тратит, чужое и без входа не отдаётся.

Прод 02.10.2026 (после фикса fix/clip-contests-access):

* `_кто_платит` смотрел только `is_active` — непродлённый пакет ведущего
  (7 900 ₽/мес) бесконечно получал 8 песен и 8 клипов в месяц;
* `GET /clip/by-drafts`, `GET /clip/{job_id}` и `/events` отвечали без
  входа: подписанная ссылка на видео, внутренний текст ошибки, а на
  несуществующий UUID — час потока «queued»;
* ручки песни по id отдавали и запускали ЧУЖОЙ черновик любому вошедшему
  (герои и гости — ПДн; генерация на чужом черновике списывалась с чужой
  квоты).
"""
from __future__ import annotations

import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, SongDraft, Subscriber
from backend.main import app
from tests.conftest import впустить

КОД = "letmein"

ТЕКСТ = {"event": "юбилей", "genre": "pop", "heroes": [{"name": "Оля"}],
         "guests": [], "theme": "", "own_lyrics": True,
         "lyrics": "[verse]\nстрока\n"}


@pytest.fixture(autouse=True)
def _без_генерации():
    """Платные вызовы замоканы во ВСЕХ тестах файла.

    Тест отказа до правки проходит дверь насквозь, и TestClient синхронно
    запускает фоновую задачу — живые платные вызовы.
    """
    with patch("backend.api.clip.run_clip_job", new=AsyncMock()), \
            patch("backend.api.studio.run_song_job", new=AsyncMock()), \
            patch("backend.api.studio.create_song_job",
                  return_value=str(uuid.uuid4())), \
            patch("backend.api.contests.run_contest_graph",
                  new=AsyncMock(return_value={
                      "program": {"event_summary": "x", "slots": [],
                                  "total_minutes": 0, "warnings": []},
                      "errors": [], "attempts": 1})):
        yield


@pytest.fixture()
def factory(monkeypatch, tmp_path):
    """Фабрика сессий SQLite in-memory, подменённая во всём приложении."""
    from backend.api import clip as clip_api
    from backend.core.settings import settings
    from backend.db import session as sm

    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    monkeypatch.delenv("CLIP_INVITE_CODE", raising=False)
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    return Session_


def _вошёл(factory, tariff: str = "host") -> tuple[TestClient, uuid.UUID]:
    client = впустить(TestClient(app), factory, tariff=tariff)
    s = factory()
    try:
        return client, s.query(Subscriber).filter_by(tariff=tariff).one().id
    finally:
        s.close()


def _истёк(factory, sid) -> None:
    s = factory()
    sub = s.get(Subscriber, sid)
    sub.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    s.commit()
    s.close()


def _чужой(factory) -> uuid.UUID:
    s = factory()
    sub = Subscriber(invite_code=f"other-{uuid.uuid4().hex[:6]}",
                     name="Другой", tariff="bundle",
                     clips_limit=1, songs_limit=1)
    s.add(sub)
    s.commit()
    return sub.id


def _draft(factory, subscriber_id=None) -> str:
    s = factory()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[{"name": "Оля"}], guests=[], track_path="/m/a.mp3",
                  subscriber_id=subscriber_id)
    s.add(d)
    s.commit()
    return str(d.id)


def _job(factory, did: str, subscriber_id=None, status: str = "done",
         error: str | None = None) -> str:
    s = factory()
    j = ClipJob(status=status, draft_id=uuid.UUID(did), stage=status,
                clip_path="/m/c.mp4", subscriber_id=subscriber_id,
                error_msg=error)
    s.add(j)
    s.commit()
    return str(j.id)


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (1, 2, 3)).save(buf, format="JPEG")
    return buf.getvalue()


def _start_clip(client, did):
    return client.post(f"/clip/{did}/start",
                       files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true",
                             "roles": json.dumps([{"role": "hero", "ord": 0}])})


# ── Задача 1: истёкший пакет ────────────────────────────────────────────


def test_истёкший_ведущий_не_пишет_текст_песни(factory):
    client, sid = _вошёл(factory)
    _истёк(factory, sid)
    r = client.post("/studio/song/lyrics", json=ТЕКСТ)
    assert r.status_code == 403
    assert "Срок пакета истёк" in r.json()["detail"]


def test_истёкший_ведущий_не_генерирует_трек(factory):
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    _истёк(factory, sid)
    r = client.post(f"/studio/song/{did}/generate", json={})
    assert r.status_code == 403


def test_истёкший_ведущий_не_запускает_клип(factory):
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    _истёк(factory, sid)
    r = _start_clip(client, did)
    assert r.status_code == 403
    assert factory().query(ClipJob).count() == 0


def test_истёкший_ведущий_не_собирает_конкурсы(factory):
    client, sid = _вошёл(factory)
    _истёк(factory, sid)
    r = client.post("/studio/contests/ask", json={})
    assert r.status_code == 403
    assert "Срок пакета истёк" in r.json()["detail"]


def test_действующий_ведущий_проходит(factory):
    client, sid = _вошёл(factory)
    assert client.post("/studio/song/lyrics", json=ТЕКСТ).status_code == 200
    assert _start_clip(client, _draft(factory, sid)).status_code == 200


@pytest.mark.parametrize("tariff", ["song", "bundle"])
def test_разовый_тариф_без_срока_пишет_песню(factory, tariff):
    """Разовые покупки не истекают: expires_at у них пуст."""
    client, sid = _вошёл(factory, tariff)
    s = factory()
    assert s.get(Subscriber, sid).expires_at is None
    assert client.post("/studio/song/lyrics", json=ТЕКСТ).status_code == 200


def test_истёкший_ведущий_видит_свои_песни_и_клипы(factory):
    """Срок закрывает трату, а не уже купленное: история остаётся."""
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    _job(factory, did, sid)
    _истёк(factory, sid)
    assert len(client.get(f"/studio/songs?ids={did}").json()) == 1
    assert client.get(f"/studio/song/{did}").status_code == 200
    assert len(client.get(f"/clip/by-drafts?ids={did}").json()) == 1


def test_истёкший_ведущий_открывает_готовую_песню_по_ссылке(factory):
    """Ссылка /app/song/<id> ведёт на экран генерации, и тот зовёт
    generate — идемпотентно отдаёт прежний job. Это не трата: истёкший
    срок не должен закрывать уже сделанную песню."""
    from backend.db.models import SongJob
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    s = factory()
    job = SongJob(draft_id=uuid.UUID(did), status="done", stage="done")
    s.add(job)
    s.commit()
    _истёк(factory, sid)
    r = client.post(f"/studio/song/{did}/generate", json={})
    assert r.status_code == 200
    assert r.json()["job_id"] == str(job.id)


# ── Задача 2: клип без входа и чужой ────────────────────────────────────


def test_без_входа_клипы_не_отдаются(factory):
    did = _draft(factory)
    jid = _job(factory, did)
    c = TestClient(app)
    assert c.get(f"/clip/by-drafts?ids={did}").status_code == 401
    assert c.get(f"/clip/{jid}").status_code == 401
    assert c.get(f"/clip/{jid}/events").status_code == 401


def test_чужие_клипы_не_видны(factory):
    client, _ = _вошёл(factory)
    чужой = _чужой(factory)
    did = _draft(factory, чужой)
    jid = _job(factory, did, чужой)
    assert client.get(f"/clip/by-drafts?ids={did}").json() == []
    assert client.get(f"/clip/{jid}").status_code == 404
    assert client.get(f"/clip/{jid}/events").status_code == 404


def test_несуществующий_клип_events_сразу_404(factory):
    client, _ = _вошёл(factory)
    assert client.get(f"/clip/{uuid.uuid4()}/events").status_code == 404


def test_свой_клип_отдаётся_со_ссылкой(factory):
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    jid = _job(factory, did, sid)
    out = client.get(f"/clip/by-drafts?ids={did}").json()
    assert [c["job_id"] for c in out] == [jid]
    st = client.get(f"/clip/{jid}").json()
    assert st["url"].startswith(f"/clip/{jid}/file")
    r = client.get(f"/clip/{jid}/events")
    assert r.status_code == 200
    assert '"status": "done"' in r.text


def test_сырая_ошибка_клипа_наружу_не_уходит(factory):
    client, sid = _вошёл(factory)
    did = _draft(factory, sid)
    jid = _job(factory, did, sid, status="failed",
               error="KieError 500 https://api.kie.ai/... key=sk-xxx")
    err = client.get(f"/clip/{jid}").json()["error"]
    assert "Kie" not in err and "http" not in err
    assert err


def test_общий_код_видит_все_клипы(factory, monkeypatch):
    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    чужой = _чужой(factory)
    did = _draft(factory, чужой)
    jid = _job(factory, did, чужой)
    c = TestClient(app)
    assert len(c.get(f"/clip/by-drafts?ids={did}&invite={КОД}").json()) == 1
    assert c.get(f"/clip/{jid}?invite={КОД}").status_code == 200
    assert c.get(f"/clip/{jid}/events?invite={КОД}").status_code == 200


def test_ссылка_на_файл_работает_без_входа(factory, tmp_path):
    """Доставка в письме/телеграме идёт подписанной ссылкой — без cookie."""
    from backend.core import clip_signing
    f = tmp_path / "c.mp4"
    f.write_bytes(b"mp4")
    did = _draft(factory)
    s = factory()
    j = ClipJob(status="done", draft_id=uuid.UUID(did), clip_path=str(f))
    s.add(j)
    s.commit()
    r = TestClient(app).get(clip_signing.sign_clip_url(str(j.id)))
    assert r.status_code == 200


# ── Песни по id: чужое не отдаётся и не тратится ────────────────────────


def test_чужой_черновик_песни_не_виден(factory):
    client, _ = _вошёл(factory)
    did = _draft(factory, _чужой(factory))
    assert client.get(f"/studio/song/{did}").status_code == 404
    assert client.get(f"/studio/songs?ids={did}").json() == []
    assert client.get(f"/studio/song/{did}/events").status_code == 404


def test_чужой_черновик_не_генерируется_и_без_обложки(factory):
    client, _ = _вошёл(factory)
    чужой = _чужой(factory)
    did = _draft(factory, чужой)
    assert client.post(f"/studio/song/{did}/generate",
                       json={"lyrics": "взлом"}).status_code == 404
    assert client.post(f"/studio/song/{did}/cover", json={}).status_code == 404
    s = factory()
    d = s.get(SongDraft, uuid.UUID(did))
    assert d.lyrics == "[verse]\nстрока\n" and d.subscriber_id == чужой


def test_свой_незакреплённый_черновик_виден_и_генерируется(factory):
    """Черновик после текста ещё без владельца (квота считается по треку):
    поток «текст → трек» вошедшего не ломается."""
    client, sid = _вошёл(factory)
    did = client.post("/studio/song/lyrics", json=ТЕКСТ).json()["draft_id"]
    assert client.get(f"/studio/song/{did}").status_code == 200
    assert client.post(f"/studio/song/{did}/generate", json={}).status_code == 200
    s = factory()
    assert s.get(SongDraft, uuid.UUID(did)).subscriber_id == sid


# ── /media: клип и фото людей мимо подписи не отдаются ──────────────────


@pytest.mark.parametrize("sub", ["clip", "song_photo", "song_voice"])
def test_media_не_отдаёт_клипы_фото_и_голос(sub):
    """Готовый клип лежит в media/factory/clip/<job_id>.mp4, а job_id
    ездит в ссылке на бота: общий mount /media отдавал его без подписи и
    без входа. Фото людей и голос гостей — ПДн, фронт их по /media не берёт.
    """
    from backend.agents.content.factory import media_config as cfg
    d = cfg.MEDIA_DIR / sub
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"probe-{uuid.uuid4().hex}.mp4"
    f.write_bytes(b"x")
    try:
        r = TestClient(app).get(f"/media/factory/{sub}/{f.name}")
        assert r.status_code == 404
    finally:
        f.unlink()


def test_media_не_отдаёт_трек_но_отдаёт_обложку():
    """Трек закрыт с 06.10.2026 — чистый файл товар бесплатной песни,
    играет через `/studio/song/{id}/audio`. Обложка по-прежнему открыта."""
    from backend.agents.content.factory import media_config as cfg
    files = []
    for sub, code in (("song", 404), ("song_cover", 200)):
        d = cfg.MEDIA_DIR / sub
        d.mkdir(parents=True, exist_ok=True)
        f = d / f"probe-{uuid.uuid4().hex}.mp3"
        f.write_bytes(b"x")
        files.append((f, sub, code))
    try:
        for f, sub, code in files:
            r = TestClient(app).get(f"/media/factory/{sub}/{f.name}")
            assert r.status_code == code, sub
    finally:
        for f, _, _ in files:
            f.unlink()
