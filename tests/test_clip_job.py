"""Тесты жизненного цикла ClipJob."""
import uuid
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, SongDraft


def _factory():
    """SQLite in-memory: одно соединение на все сессии."""
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)


def test_clip_job_model_fields():
    """Модель хранит связь с драфтом, согласие и прогресс по сценам."""
    Session_ = _factory()
    s = Session_()
    d = SongDraft(event="юбилей", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    s.add(d)
    s.commit()

    job = ClipJob(id=uuid.uuid4(), draft_id=d.id, status="running",
                  stage="queued", contact="@mihail", contact_kind="telegram",
                  consent_at=datetime.now(timezone.utc),
                  scenes_total=12, scenes_done=0)
    s.add(job)
    s.commit()

    got = s.get(ClipJob, job.id)
    assert got.draft_id == d.id
    assert got.status == "running"
    assert got.consent_at is not None
    assert got.scenes_total == 12
    assert got.clip_path is None
