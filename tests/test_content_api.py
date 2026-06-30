"""Tests for content API and static file mounting."""
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import ContentDraft
from backend.db.session import Base
from backend.main import app


def test_media_mount_registered():
    """StaticFiles mount /media зарегистрирован в приложении."""
    mounts = [r.path for r in app.routes if getattr(r, "path", "") == "/media"]
    assert "/media" in mounts


@pytest.fixture()
def client(monkeypatch):
    """Строит TestClient с SQLite in-memory и подменяет SessionLocal.

    Returns:
        Кортеж (TestClient, Session_) для использования в тестах.
    """
    from backend.db import session as session_module

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    Session_ = session_module.sessionmaker(bind=engine, expire_on_commit=False)
    monkeypatch.setattr(session_module, "SessionLocal", Session_)
    return TestClient(app), Session_


def test_create_text_creates_draft(client):
    """POST /content/draft/text создаёт строку в content_drafts со статусом review."""
    c, Session_ = client
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(return_value={"post_text": "Готовый текст"})):
        r = c.post("/content/draft/text",
                   json={"rubric": "niche_pain", "niche": "seller"})
    assert r.status_code == 200
    data = r.json()
    assert data["post_text"] == "Готовый текст"
    assert data["rubric"] == "niche_pain"
    assert data["niche"] == "seller"
    assert data["draft_id"]
    # строка реально в БД
    with Session_() as db:
        row = db.get(ContentDraft, uuid.UUID(data["draft_id"]))
        assert row is not None
        assert row.post_text == "Готовый текст"
        assert row.status == "review"


def test_create_text_auto_rotation_when_empty(client):
    """Пустые rubric/niche → авто-ротация через next_pair(COUNT(*))."""
    c, _ = client
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(return_value={"post_text": "T"})):
        r = c.post("/content/draft/text", json={})
    assert r.status_code == 200
    assert r.json()["rubric"] in ("agent_in_action", "before_after", "how_it_works",
                                  "meta_case", "niche_pain")


def test_create_text_llm_down_returns_503(client):
    """LLMChainExhaustedError → HTTP 503."""
    c, _ = client
    from backend.core.llm_router import LLMChainExhaustedError
    with patch("backend.api.content.generate_text_node",
               new=AsyncMock(side_effect=LLMChainExhaustedError(
                   task_type="content", last_error="down"))):
        r = c.post("/content/draft/text", json={"rubric": "niche_pain", "niche": "seller"})
    assert r.status_code == 503
