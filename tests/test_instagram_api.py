"""Приём черновика поста Instagram: проверка формы, сохранение, превью Михаилу (спека 2026-11-18)."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.leads import get_db
from backend.db.models import Base, IgPost
from backend.main import app
from backend.services import ig_telegram
from tests.conftest import register_sqlite_json_merge

V = {"url": "https://files.example.ru/a/1.mp4", "type": "video"}
I = {"url": "https://files.example.ru/a/2.jpg", "type": "image"}


@pytest.fixture()
def env(monkeypatch):
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    f = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    def _get_db():
        with f() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    drafts = []

    async def send_draft(pid):
        drafts.append(pid)
        return True
    monkeypatch.setattr(ig_telegram, "send_draft", send_draft)
    yield TestClient(app), f, drafts
    app.dependency_overrides.clear()


def test_карусель_сохраняется_черновиком_и_идёт_михаилу(env):
    client, f, drafts = env
    r = client.post("/leads/instagram/posts", json={"kind": "carousel", "caption": "Хук #ии",
                                                    "media": [V, I, V], "collaborators": ["@ai_digital_service_1.0"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "draft" and body["telegram"] is True
    assert drafts == [body["id"]]
    with f() as s:
        p = s.scalars(select(IgPost)).one()
        assert p.media == [V, I, V] and p.collaborators == ["ai_digital_service_1.0"]


@pytest.mark.parametrize("payload", [
    {"kind": "carousel", "media": [V]},                       # меньше 2 слайдов
    {"kind": "carousel", "media": [I] * 11},                  # больше 10
    {"kind": "reel", "media": [I]},                           # рилс не из видео
    {"kind": "reel", "media": [V, V]},
    {"kind": "image", "media": [V]},
    {"kind": "reel", "media": [{"url": "http://x/1.mp4", "type": "video"}]},   # не https
    {"kind": "reel", "media": [V], "caption": "я" * 2201},
    {"kind": "reel", "media": [V], "collaborators": ["a", "b", "c", "d"]},
    {"kind": "story", "media": [V]},
])
def test_неверная_форма_отклоняется_и_не_сохраняется(env, payload):
    client, f, drafts = env
    assert client.post("/leads/instagram/posts", json=payload).status_code == 422
    with f() as s:
        assert s.scalars(select(IgPost)).all() == []
    assert drafts == []


def test_список_и_повторная_отправка(env):
    client, _, drafts = env
    pid = client.post("/leads/instagram/posts", json={"kind": "reel", "media": [V]}).json()["id"]
    assert [p["id"] for p in client.get("/leads/instagram/posts").json()] == [pid]
    assert client.post(f"/leads/instagram/posts/{pid}/resend").json()["telegram"] is True
    assert drafts == [pid, pid]
    assert client.post("/leads/instagram/posts/не-uuid/resend").status_code == 404
