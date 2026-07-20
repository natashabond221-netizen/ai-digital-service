"""Тесты жизненного цикла ClipJob."""
import asyncio
import uuid
import uuid as _uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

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


def _draft(fac):
    s = fac()
    d = SongDraft(event="юбилей", genre="pop",
                  lyrics="[verse]\nДед у реки\nЛодка на воде\n",
                  heroes=[], guests=[], track_path="/media/song/a.mp3",
                  title="Деду")
    s.add(d)
    s.commit()
    return str(d.id)


def test_clip_job_lifecycle_done(tmp_path):
    """Счастливый путь: клип собран, путь записан, файл фото стёрт с диска.

    Фото кладётся настоящим файлом и проверяется его отсутствие: подмена
    _drop_photo моком проверяла бы только запись в БД, а требование спеки
    «фото не хранится» осталось бы недоказанным.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path=str(photo), session_factory=fac)

    with patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes",
                      new=AsyncMock(return_value=[
                          {"index": 0, "path": "http://v/0.mp4", "status": "done"}])), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "done"
    assert job.clip_path == "/media/clip/final.mp4"
    assert job.photo_path is None, "ссылка на фото должна быть очищена"
    assert not photo.exists(), "сам файл фото должен быть удалён с диска"


def test_photo_deleted_even_when_job_fails(tmp_path):
    """Фото стирается и при провале — иначе чужое лицо остаётся на диске."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero2.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path=str(photo), session_factory=fac)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_frames", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert not photo.exists(), "фото должно быть удалено и при падении"


def test_clip_job_failure_keeps_song():
    """Сборка упала → failed, но песня пользователя цела."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path="/media/clip/photo.jpg",
                             session_factory=fac)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_frames", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "failed"
    assert job.error_msg
    draft = fac().get(SongDraft, _uuid.UUID(draft_id))
    assert draft.track_path == "/media/song/a.mp3"


def test_render_scenes_called_with_video_fn(tmp_path):
    """render_scenes получает генератор видео.

    Остальные тесты подменяют render_scenes целиком, поэтому пропущенный
    обязательный video_fn всплыл бы только на проде — TypeError посреди
    оплаченного прогона.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    seen = {}

    async def fake_render(scenes, *, video_fn, **kw):
        seen["video_fn"] = video_fn
        return [{"index": 0, "path": "http://v/0.mp4", "status": "done"}]

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photo_path=str(tmp_path / "nope.jpg"),
                             session_factory=fac)

    with patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes", new=fake_render), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["video_fn"] is cj.generate_video_grok


def test_clip_sanation_closes_stale():
    """Не переживший рестарт job закрывается, свежий не трогается."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    s = fac()
    old = ClipJob(id=_uuid.uuid4(), status="running", stage="video",
                  last_seen_at=datetime.now(timezone.utc) - timedelta(hours=3))
    fresh = ClipJob(id=_uuid.uuid4(), status="running", stage="video",
                    last_seen_at=datetime.now(timezone.utc))
    s.add_all([old, fresh])
    s.commit()

    n = cj.sanate_stale_clip_jobs(stale_after_minutes=90, session_factory=Session_)
    assert n == 1
    s2 = fac()
    assert s2.get(ClipJob, old.id).status == "failed"
    assert s2.get(ClipJob, fresh.id).status == "running"
