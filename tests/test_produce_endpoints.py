"""POST /produce ставит фоновый job (202+job_id); GET читает статус."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.api.screenwriter import get_db
from backend.db.models import Base, ContentScript, ProduceJob
from backend.main import app
from tests.conftest import register_sqlite_json_merge


@pytest.fixture()
def db_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    register_sqlite_json_merge(engine)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


@pytest.fixture()
def client(db_factory):
    def _get_db():
        with db_factory() as s:
            yield s
    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture()
def seeded_script_id(db_factory):
    """chosen ContentScript с валидным JSONB script — как в Task 4."""
    sid = uuid.uuid4()
    script = {
        "mode": "sales_reels", "topic": "t", "logline": "l", "tone": "w",
        "message": "m", "pain": "p", "aspect_ratio": "9:16",
        "beats": [{"index": i, "purpose": "p", "action": "a"} for i in range(3)],
    }
    with db_factory() as s:
        s.add(ContentScript(id=sid, mode="sales_reels", topic="t", script=script,
                             status="chosen", variant_group=uuid.uuid4()))
        s.commit()
    return str(sid)


async def _noop(*a, **k):
    return None


@pytest.fixture(autouse=True)
def _create_produce_job_uses_test_db(monkeypatch, db_factory):
    # create_produce_job по умолчанию открывает session_factory=get_session
    # (реальный SessionLocal, не тестовую sqlite) — подменяем на db_factory,
    # чтобы idempotency-запрос и создание job'а работали над тестовой БД.
    import backend.api.screenwriter as sw
    from backend.agents.content.factory.produce_job import create_produce_job

    def _create(script_id, *, session_factory=None):
        return create_produce_job(script_id, session_factory=db_factory)

    monkeypatch.setattr(sw, "create_produce_job", _create)


def test_produce_returns_job_id(client, monkeypatch, seeded_script_id):
    # работника подменяем — не гоняем реальную генерацию
    monkeypatch.setattr("backend.api.screenwriter.run_produce_job", _noop)
    r = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    assert r.status_code == 202
    assert "job_id" in r.json()


def test_produce_running_is_idempotent(client, monkeypatch, seeded_script_id,
                                       db_factory):
    monkeypatch.setattr("backend.api.screenwriter.run_produce_job", _noop)
    r1 = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    r2 = client.post(f"/screenwriter/scripts/{seeded_script_id}/produce")
    assert r1.json()["job_id"] == r2.json()["job_id"]


def test_get_job_status(client, db_factory):
    jid = uuid.uuid4()
    with db_factory() as s:
        s.add(ProduceJob(id=jid, status="done", stats={"scenes_ok": 5},
                        final_video_path="/x/final.mp4"))
        s.commit()
    r = client.get(f"/screenwriter/produce-jobs/{jid}")
    assert r.status_code == 200
    assert r.json()["status"] == "done"
    assert r.json()["final_video_path"] == "/x/final.mp4"


def test_get_job_404(client):
    r = client.get(f"/screenwriter/produce-jobs/{uuid.uuid4()}")
    assert r.status_code == 404
