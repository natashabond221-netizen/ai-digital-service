"""Доступ к запуску клипа: только вошедший, по своей квоте, из своей песни.

Прод 02.10.2026: анонимный `POST /clip/<uuid>/start` без cookie и без кода
дошёл до «Черновик не найден» — то есть прошёл и проверку доступа, и
квоту. При пустом `CLIP_INVITE_CODE` старая проверка пускала любого как
«своего», без личной квоты. Клип стоит ~306 ₽ реальных денег.
"""
from __future__ import annotations

import io
import json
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


@pytest.fixture(autouse=True)
def _без_генерации():
    """Сборка клипа замокана во ВСЕХ тестах файла.

    Тест, проверяющий отказ, до правки проходит дверь насквозь, и
    TestClient синхронно запускает фоновую сборку — живые платные вызовы.
    """
    with patch("backend.api.clip.run_clip_job",
               new=AsyncMock(return_value=None)):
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


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (1, 2, 3)).save(buf, format="JPEG")
    return buf.getvalue()


def _draft(factory, subscriber_id=None) -> str:
    s = factory()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], track_path="/m/a.mp3",
                  subscriber_id=subscriber_id)
    s.add(d)
    s.commit()
    return str(d.id)


def _sub_id(factory, tariff: str):
    s = factory()
    try:
        return s.query(Subscriber).filter_by(tariff=tariff).one().id
    finally:
        s.close()


def _post(client, did, query: str = ""):
    return client.post(f"/clip/{did}/start{query}",
                       files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true",
                             "roles": json.dumps([{"role": "hero", "ord": 0}])})


def test_аноним_без_общего_кода_получает_401(factory):
    """Регресс дыры 02.10: пустой CLIP_INVITE_CODE не должен пускать всех."""
    r = _post(TestClient(app), _draft(factory))
    assert r.status_code == 401


def test_аноним_с_неверным_кодом_получает_401(factory, monkeypatch):
    """Неверный общий код — та же дверь, что и без кода."""
    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    r = _post(TestClient(app), _draft(factory), query="?invite=nope")
    assert r.status_code == 401


def test_неверный_код_в_форме_больше_не_пускает(factory, monkeypatch):
    """Код из формы не вход: иначе старый фронт обходил бы сессию."""
    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    r = TestClient(app).post(
        f"/clip/{_draft(factory)}/start",
        files={"photos": ("h.jpg", _photo(), "image/jpeg")},
        data={"contact": "@m", "contact_kind": "telegram", "consent": "true",
              "invite": КОД,
              "roles": json.dumps([{"role": "hero", "ord": 0}])})
    assert r.status_code == 401


def test_покупатель_песни_упирается_в_квоту(factory):
    """Тариф song — клипов ноль: 429 до первой платной сцены."""
    client = впустить(TestClient(app), factory, tariff="song")
    did = _draft(factory, _sub_id(factory, "song"))
    r = _post(client, did)
    assert r.status_code == 429
    assert "закончились" in r.json()["detail"]


def test_покупатель_связки_запускает_клип_своей_песни(factory):
    """Связка даёт клип: своя песня проходит, задача помечена владельцем."""
    client = впустить(TestClient(app), factory, tariff="bundle")
    sid = _sub_id(factory, "bundle")
    did = _draft(factory, sid)
    r = _post(client, did)
    assert r.status_code == 200, r.text
    s = factory()
    assert s.query(ClipJob).one().subscriber_id == sid


def test_чужая_песня_даёт_404(factory):
    """Чужой черновик — 404, не 403: существование не подтверждаем."""
    client = впустить(TestClient(app), factory, tariff="bundle")
    s = factory()
    чужой = Subscriber(invite_code="other-01", name="Другой",
                       tariff="bundle", clips_limit=1, songs_limit=1)
    s.add(чужой)
    s.commit()
    did = _draft(factory, чужой.id)
    r = _post(client, did)
    assert r.status_code == 404
    assert factory().query(ClipJob).count() == 0


def test_общий_код_проходит_без_квоты(factory, monkeypatch):
    """Вход владельца/демо по общему коду сохранён — без личной квоты."""
    monkeypatch.setenv("CLIP_INVITE_CODE", КОД)
    did = _draft(factory)
    r = _post(TestClient(app), did, query=f"?invite={КОД}")
    assert r.status_code == 200, r.text
    assert factory().query(ClipJob).one().subscriber_id is None
