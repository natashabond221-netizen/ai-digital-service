"""MCP aids-instagram: публикует только пост, одобренный кнопкой Михаила (спека 2026-11-18)."""
from __future__ import annotations

import asyncio
import uuid

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.settings import settings
from backend.db.models import Base, IgPost
from backend.mcp import instagram as mcp_ig
from backend.services.instagram_graph import GraphError
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def factory(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autoflush=False)
    import backend.db.session as session_module
    monkeypatch.setattr(session_module, "SessionLocal", f)
    monkeypatch.setattr(settings, "instagram_access_token", "tok")
    monkeypatch.setattr(settings, "instagram_user_id", "17841")
    return f


@pytest.fixture()
def graph(monkeypatch):
    calls: list[dict] = []
    state = {"fail": None}

    async def publish(self, kind, media, caption, cover_url=None, collaborators=None):
        calls.append({"kind": kind, "media": media, "caption": caption, "cover": cover_url, "collab": collaborators})
        self.log({"call": "POST 17841/media_publish", "result": {"id": "m1"}})
        if state["fail"]:
            raise GraphError(state["fail"])
        return {"id": "m1", "permalink": "https://www.instagram.com/p/x/"}

    monkeypatch.setattr(mcp_ig.InstagramGraph, "publish", publish)
    return calls, state


def _post(f, status="approved", **kw) -> str:
    with f() as s:
        p = IgPost(kind=kw.get("kind", "reel"), caption="Подпись",
                   media=kw.get("media", [{"url": "https://files.example.ru/a/1.mp4", "type": "video"}]),
                   cover_url=kw.get("cover"), collaborators=["ai_digital_service_1.0"], status=status)
        s.add(p)
        s.commit()
        return str(p.id)


def call(name, args=None):
    return asyncio.run(mcp_ig.call_tool(name, args or {}))


def test_одобренный_пост_публикуется_по_своим_ссылкам(factory, graph):
    calls, _ = graph
    pid = _post(factory, cover="https://files.example.ru/a/cover.jpg")
    out = call("ig_publish", {"post_id": pid})
    assert out["permalink"] == "https://www.instagram.com/p/x/"
    assert calls[0]["media"] == [{"url": "https://files.example.ru/a/1.mp4", "type": "video"}]
    assert calls[0]["cover"] == "https://files.example.ru/a/cover.jpg"
    assert calls[0]["collab"] == ["ai_digital_service_1.0"]
    with factory() as s:
        p = s.get(IgPost, uuid.UUID(pid))
        assert p.status == "published" and p.ig_media_id == "m1" and p.published_at is not None
        assert p.steps[-1]["call"] == "POST 17841/media_publish"


@pytest.mark.parametrize("status", ["draft", "cancelled", "published", "publishing", "failed"])
def test_без_кнопки_не_публикует(factory, graph, status):
    calls, _ = graph
    pid = _post(factory, status=status)
    with pytest.raises(mcp_ig.ToolFailed, match="не одобрен"):
        call("ig_publish", {"post_id": pid})
    assert calls == []
    with factory() as s:
        assert s.get(IgPost, uuid.UUID(pid)).status == status


def test_второе_нажатие_не_публикует_дважды(factory, graph):
    calls, _ = graph
    pid = _post(factory)
    call("ig_publish", {"post_id": pid})
    with pytest.raises(mcp_ig.ToolFailed):
        call("ig_publish", {"post_id": pid})
    assert len(calls) == 1


def test_отказ_instagram_пишется_в_пост(factory, graph):
    _, state = graph
    state["fail"] = "Graph API 400: Видео слишком длинное"
    pid = _post(factory)
    with pytest.raises(mcp_ig.ToolFailed, match="слишком длинное"):
        call("ig_publish", {"post_id": pid})
    with factory() as s:
        p = s.get(IgPost, uuid.UUID(pid))
        assert p.status == "failed" and "слишком длинное" in p.error and p.steps


def test_нет_ключа_понятная_ошибка(factory, graph, monkeypatch):
    monkeypatch.setattr(settings, "instagram_access_token", None)
    pid = _post(factory)
    with pytest.raises(mcp_ig.ToolFailed, match="не настроен"):
        call("ig_publish", {"post_id": pid})
    with factory() as s:
        assert s.get(IgPost, uuid.UUID(pid)).status == "approved"
