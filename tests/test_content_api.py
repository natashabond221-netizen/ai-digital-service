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


# ---------------------------------------------------------------------------
# Task 4: image / video endpoints
# ---------------------------------------------------------------------------

def _make_draft(Session_) -> str:
    """Создаёт черновик в тестовой БД и возвращает его id (str)."""
    import uuid as _u
    did = _u.uuid4()
    with Session_() as db:
        db.add(ContentDraft(id=did, rubric="niche_pain", niche="seller",
                            post_text="t", video_status="skipped", status="review"))
        db.commit()
    return str(did)


def test_image_happy(client):
    """POST /content/draft/{id}/image с валидным ratio → 200 ok=True, image_url /media/."""
    c, Session_ = client
    did = _make_draft(Session_)

    async def _fake_image(state, *, client, aspect_ratio="9:16"):
        return {"image_path": "/abs/media/content_drafts/x_cover.png", "kie_task_ids": {}}

    with patch("backend.api.content.generate_image_node", new=_fake_image), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "16:9"})
    assert r.status_code == 200
    data = r.json()
    assert data["ok"] is True
    assert data["image_path"].endswith("x_cover.png")
    assert data["image_url"].startswith("/media/")


def test_image_invalid_ratio_422(client):
    """aspect_ratio не из списка → 422."""
    c, Session_ = client
    did = _make_draft(Session_)
    r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "4:5"})
    assert r.status_code == 422


def test_image_degraded_returns_200_ok_false(client):
    """Узел вернул image_path=None (деградация) → HTTP 200, ok=False."""
    c, Session_ = client
    did = _make_draft(Session_)

    async def _fail_image(state, *, client, aspect_ratio="9:16"):
        return {"image_path": None, "errors": ["image: kie down"], "kie_task_ids": {}}

    with patch("backend.api.content.generate_image_node", new=_fail_image), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/image", json={"aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert r.json()["ok"] is False
    assert r.json()["image_path"] is None


def test_image_unknown_draft_404(client):
    """Несуществующий draft_id → 404."""
    c, _ = client
    import uuid as _u
    r = c.post(f"/content/draft/{_u.uuid4()}/image", json={"aspect_ratio": "9:16"})
    assert r.status_code == 404


def test_video_happy(client):
    """POST /content/draft/{id}/video с валидным ratio → 200 ok=True, video_status=ok."""
    c, Session_ = client
    did = _make_draft(Session_)

    async def _fake_video(state, *, client, aspect_ratio="9:16"):
        return {"video_path": "/abs/media/content_drafts/x_reel.mp4",
                "video_status": "ok", "kie_task_ids": {}}

    with patch("backend.api.content.generate_video_node", new=_fake_video), \
         patch("backend.api.content._load_kie_client"):
        r = c.post(f"/content/draft/{did}/video", json={"aspect_ratio": "9:16"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["video_status"] == "ok"
