"""Таблица clip_photos: фото участников клипа с ролями."""
import uuid

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from backend.db.models import Base, ClipJob, ClipPhoto, SongDraft


def _factory():
    """SQLite in-memory с включёнными внешними ключами.

    Каскад `ondelete="CASCADE"` в SQLite работает только при
    `PRAGMA foreign_keys=ON` — без него тест каскада был бы ложнозелёным.
    """
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool, future=True)
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _rec):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    from backend.db import session as sm
    return sm.sessionmaker(bind=engine, expire_on_commit=False)


def _job(session):
    """Кладёт черновик и задачу клипа, отдаёт задачу."""
    d = SongDraft(event="день рождения", genre="pop", lyrics="[verse] x",
                  heroes=[], guests=[])
    session.add(d)
    session.commit()
    job = ClipJob(id=uuid.uuid4(), draft_id=d.id, status="running",
                  stage="queued")
    session.add(job)
    session.commit()
    return job


def test_photos_store_role_and_order():
    """Фото хранит роль и порядковый номер: герой, гости по очереди."""
    Session_ = _factory()
    s = Session_()
    job = _job(s)

    s.add_all([
        ClipPhoto(job_id=job.id, path="/m/hero.jpg", role="hero", ord=0),
        ClipPhoto(job_id=job.id, path="/m/g0.jpg", role="guest", ord=0),
        ClipPhoto(job_id=job.id, path="/m/g1.jpg", role="guest", ord=1),
    ])
    s.commit()

    got = s.execute(select(ClipPhoto).where(ClipPhoto.job_id == job.id)
                    .order_by(ClipPhoto.role, ClipPhoto.ord)).scalars().all()
    assert [(p.role, p.ord) for p in got] == [
        ("guest", 0), ("guest", 1), ("hero", 0)]


def test_photo_path_nullable_after_cleanup():
    """path=None допустим: после сборки копия стирается, строка остаётся."""
    Session_ = _factory()
    s = Session_()
    job = _job(s)

    p = ClipPhoto(job_id=job.id, path="/m/hero.jpg", role="hero", ord=0)
    s.add(p)
    s.commit()

    p.path = None
    s.commit()
    assert s.get(ClipPhoto, p.id).path is None


def test_photos_deleted_with_job():
    """Удаление задачи уносит её фото — чужие лица не остаются в БД."""
    Session_ = _factory()
    s = Session_()
    job = _job(s)
    s.add(ClipPhoto(job_id=job.id, path="/m/hero.jpg", role="hero", ord=0))
    s.commit()

    s.delete(job)
    s.commit()

    left = s.execute(select(ClipPhoto)).scalars().all()
    assert left == [], "фото должны уйти каскадом вместе с задачей"


def test_role_is_validated():
    """Роль вне hero/guest/together отбивается на уровне приложения."""
    with pytest.raises(ValueError):
        ClipPhoto(job_id=uuid.uuid4(), path="/m/x.jpg", role="stranger", ord=0)
