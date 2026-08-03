"""Защита баланса: инвайт-код и суточный лимит запусков."""
import io
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, SongDraft
from backend.main import app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    from backend.core.settings import settings
    from backend.db import session as sm
    monkeypatch.setattr(settings, "audit_hmac_secret", "test-secret")
    monkeypatch.setenv("CLIP_INVITE_CODE", "letmein")
    # Загрузки — во временную папку (см. пояснение в test_clip_api.py).
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "UPLOAD_DIR", tmp_path / "upload")
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    Session_ = sm.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(sm, "SessionLocal", Session_)
    return TestClient(app)


def _photo() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (512, 512), (1, 2, 3)).save(buf, format="JPEG")
    return buf.getvalue()


def _draft() -> str:
    from backend.db import session as sm
    s = sm.SessionLocal()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse]\nстрока\n",
                  heroes=[], guests=[], track_path="/m/a.mp3")
    s.add(d)
    s.commit()
    return str(d.id)


def _post(client, did, code="letmein"):
    return client.post(f"/clip/{did}/start",
                       files={"photos": ("h.jpg", _photo(), "image/jpeg")},
                       data={"contact": "@m", "contact_kind": "telegram",
                             "consent": "true", "invite": code,
                             "roles": json.dumps([{"role": "hero", "ord": 0}])})


def test_wrong_invite_rejected(client):
    """Публичная кнопка без кода сожгла бы баланс."""
    assert _post(client, _draft(), code="nope").status_code == 403


def test_daily_limit_enforced(client, monkeypatch):
    """Исчерпав суточный лимит генераций, сервис отвечает 429."""
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "DAILY_LIMIT", 2)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200
        assert _post(client, _draft()).status_code == 200
        assert _post(client, _draft()).status_code == 429


def test_limit_survives_restart(client, monkeypatch):
    """Счётчик живёт в БД: перезапуск процесса не обнуляет потолок трат."""
    from backend.api import clip as clip_api
    monkeypatch.setattr(clip_api, "DAILY_LIMIT", 1)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(client, _draft()).status_code == 200

    # Новый TestClient = новый процесс приложения; БД та же.
    fresh = TestClient(app)
    with patch("backend.api.clip.run_clip_job", new=AsyncMock(return_value=None)):
        assert _post(fresh, _draft()).status_code == 429
