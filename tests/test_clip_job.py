"""Тесты жизненного цикла ClipJob."""
import asyncio
import uuid
import uuid as _uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from sqlalchemy import select

from backend.agents.content.factory.clip_storyboard import ClipScene
from backend.db.models import Base, ClipJob, ClipPhoto, SongDraft

_STORYBOARD = [ClipScene(index=0, beat="b", prompt_ru="кадр", cast=["hero"])]


def _work_copy(fac, jid):
    """Путь к рабочей копии фото героя (после уборки — None)."""
    row = fac().execute(
        select(ClipPhoto).where(ClipPhoto.job_id == _uuid.UUID(jid))
        .where(ClipPhoto.role == "hero")).scalars().first()
    return row.path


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
    """Счастливый путь: клип собран, путь записан, копия фото стёрта с диска.

    Фото кладётся настоящим файлом и проверяется отсутствие РАБОЧЕЙ КОПИИ:
    подмена _drop_photo моком проверяла бы только запись в БД, а требование
    спеки «фото не хранится» осталось бы недоказанным. Оригинал при этом
    обязан уцелеть — см. test_original_photo_is_never_deleted.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)
    work_copy = _work_copy(fac, jid)

    with patch.object(cj, "build_clip_storyboard",
                      new=AsyncMock(return_value=_STORYBOARD)), \
         patch.object(cj, "build_frames",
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
    assert _work_copy(fac, jid) is None, "ссылка на фото должна быть очищена"
    assert not Path(work_copy).exists(), "копия фото должна быть удалена с диска"


def test_photo_deleted_even_when_job_fails(tmp_path):
    """Копия фото стирается и при провале — иначе чужое лицо остаётся на диске."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero2.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)
    work_copy = _work_copy(fac, jid)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_clip_storyboard", side_effect=_boom):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert not Path(work_copy).exists(), "копия должна быть удалена и при падении"
    assert photo.exists(), "оригинал цел даже при падении"


def test_original_photo_is_never_deleted(tmp_path):
    """Оригинал фото остаётся на диске — стирается только копия прогона.

    Реальный инцидент 2026-07-20: отладочный прогон получил путь к фото на
    Рабочем столе и `os.remove` стёр личный файл пользователя. Конвейер не
    имеет права удалять то, что не создавал сам.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    original = tmp_path / "Рабочий стол" / "дед.jpg"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"\xff\xd8\xff\xe0 personal photo")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(original), "hero", 0)], session_factory=fac)

    work_copy = _work_copy(fac, jid)
    assert work_copy != str(original), "в задачу должна лечь копия, не оригинал"
    assert Path(work_copy).exists(), "копия сделана до старта прогона"

    with patch.object(cj, "build_clip_storyboard",
                      new=AsyncMock(return_value=_STORYBOARD)), \
         patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes",
                      new=AsyncMock(return_value=[
                          {"index": 0, "path": "http://v/0.mp4", "status": "done"}])), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert original.exists(), "ОРИГИНАЛ пользователя трогать нельзя"
    assert not Path(work_copy).exists(), "копия прогона должна быть стёрта"


def test_clip_job_failure_keeps_song(tmp_path):
    """Сборка упала → failed, но песня пользователя цела."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero3.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)

    async def _boom(*a, **k):
        raise RuntimeError("kie down")

    with patch.object(cj, "build_clip_storyboard", side_effect=_boom):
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

    photo = tmp_path / "hero4.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")

    draft_id = _draft(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)

    with patch.object(cj, "build_clip_storyboard",
                      new=AsyncMock(return_value=_STORYBOARD)), \
         patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes", new=fake_render), \
         patch.object(cj, "assemble_clip",
                      new=AsyncMock(return_value="/media/clip/final.mp4")), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))

    assert seen["video_fn"] is cj.generate_video_grok_15


def _run_clip_with_timings(cj, fac, tmp_path, *, draft_id, jid,
                           fetch_result):
    """Гоняет клип, подменив чтение таймкодов, и отдаёт вызов assemble_clip.

    Args:
        cj: модуль clip_job.
        fac: фабрика сессий.
        tmp_path: временный каталог теста.
        draft_id: идентификатор драфта.
        jid: идентификатор задачи.
        fetch_result: чем отвечает fetch_lyric_timings (или исключение).

    Returns:
        Kwargs, с которыми был вызван assemble_clip.
    """
    assemble = AsyncMock(return_value="/media/clip/final.mp4")
    fetch = AsyncMock(**({"side_effect": fetch_result}
                         if isinstance(fetch_result, Exception)
                         else {"return_value": fetch_result}))
    with patch.object(cj, "build_clip_storyboard",
                      new=AsyncMock(return_value=_STORYBOARD)), \
         patch.object(cj, "build_frames",
                      new=AsyncMock(return_value=[
                          {"index": 0, "prompt": "p", "frame_url": "http://x/0.png"}])), \
         patch.object(cj, "render_scenes",
                      new=AsyncMock(return_value=[
                          {"index": 0, "path": "http://v/0.mp4", "status": "done"}])), \
         patch.object(cj, "fetch_lyric_timings", new=fetch), \
         patch.object(cj, "assemble_clip", new=assemble), \
         patch.object(cj, "deliver_clip", new=AsyncMock(return_value=None)):
        asyncio.run(cj.run_clip_job(jid, draft_id, session_factory=fac))
    return assemble.await_args.kwargs, fetch


def _draft_with_suno_ids(fac, *, task_id="task-1", audio_id="aud-1"):
    """Драфт песни с сохранёнными идентификаторами Suno."""
    s = fac()
    d = SongDraft(event="юбилей", genre="pop",
                  lyrics="[verse]\nДед у реки\nЛодка на воде\n",
                  heroes=[], guests=[], track_path="/media/song/a.mp3",
                  title="Деду", suno_task_id=task_id, suno_audio_id=audio_id)
    s.add(d)
    s.commit()
    return str(d.id)


def test_clip_job_passes_timings_to_assembly(tmp_path):
    """Таймкоды прочитаны по id драфта и ушли в сборку субтитров."""
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
    draft_id = _draft_with_suno_ids(fac, task_id="task-9", audio_id="aud-9")
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)

    words = [{"word": "Догорал ", "startS": 14.362, "endS": 15.0},
             {"word": "день\n", "startS": 15.08, "endS": 17.7}]
    kwargs, fetch = _run_clip_with_timings(cj, fac, tmp_path, draft_id=draft_id,
                                           jid=jid, fetch_result=words)

    fetch.assert_awaited_once_with("task-9", "aud-9")
    assert kwargs["timings"], "таймкоды не доехали до сборки"
    assert kwargs["timings"][0]["start"] == 14.362
    assert fac().get(ClipJob, _uuid.UUID(jid)).status == "done"


def test_clip_job_without_suno_ids_still_builds(tmp_path):
    """Старая песня без suno_task_id собирается в клип без падения.

    Идентификаторов у песен до этой правки нет и взять их неоткуда —
    такие задачи обязаны идти по равномерному фолбэку, а не падать.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
    draft_id = _draft(fac)                     # без suno_task_id
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)

    kwargs, fetch = _run_clip_with_timings(cj, fac, tmp_path, draft_id=draft_id,
                                           jid=jid, fetch_result=None)

    assert fetch.await_count == 0, "без id ходить в сеть незачем"
    assert kwargs["timings"] is None
    assert fac().get(ClipJob, _uuid.UUID(jid)).status == "done"


def test_clip_job_survives_timings_failure(tmp_path):
    """Отказ эндпоинта таймкодов не роняет оплаченный клип.

    К этому моменту за сцены уже заплачено ~310-410 кредитов: субтитры не
    имеют права стать причиной падения.
    """
    from backend.agents.content.factory import clip_job as cj
    Session_ = _factory()

    def fac():
        return Session_()

    photo = tmp_path / "hero.jpg"
    photo.write_bytes(b"\xff\xd8\xff\xe0 fake jpeg")
    draft_id = _draft_with_suno_ids(fac)
    jid = cj.create_clip_job(draft_id, contact="@m", contact_kind="telegram",
                             photos=[(str(photo), "hero", 0)], session_factory=fac)

    kwargs, _ = _run_clip_with_timings(cj, fac, tmp_path, draft_id=draft_id,
                                       jid=jid,
                                       fetch_result=RuntimeError("KIE лёг"))

    assert kwargs["timings"] is None, "фолбэк вместо падения"
    job = fac().get(ClipJob, _uuid.UUID(jid))
    assert job.status == "done"
    assert job.clip_path == "/media/clip/final.mp4"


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
