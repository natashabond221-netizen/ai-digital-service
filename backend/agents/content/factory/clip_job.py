"""Жизненный цикл сборки клипа. Зеркалит song_job."""
from __future__ import annotations

import os
import uuid as _uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import update

from backend.db.models import ClipJob, SongDraft
from backend.db.session import get_session

from .clip_pipeline import (assemble_clip, build_frames, deliver_clip,
                            render_scenes, song_to_script)
from .media_clients import generate_video_grok
from .media_config import MEDIA_DIR

CLIP_DIR = MEDIA_DIR / "clip"


def _drop_photo(path: str | None) -> None:
    """Удаляет фото героя: дольше сборки оно не хранится."""
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        logger.warning("не удалось удалить фото {}", path)


def create_clip_job(draft_id: str, *, contact: str, contact_kind: str,
                    photo_path: str, session_factory=get_session) -> str:
    """Создаёт запись задачи в статусе running.

    Args:
        draft_id: идентификатор SongDraft.
        contact: куда доставить ссылку.
        contact_kind: telegram или email.
        photo_path: локальный путь к фото героя.
        session_factory: фабрика сессий (подменяется в тестах).

    Returns:
        Идентификатор созданного ClipJob строкой.
    """
    jid = _uuid.uuid4()
    with session_factory() as s:
        s.add(ClipJob(id=jid, status="running", stage="queued",
                      draft_id=_uuid.UUID(draft_id), contact=contact,
                      contact_kind=contact_kind, photo_path=photo_path,
                      consent_at=datetime.now(timezone.utc)))
        s.commit()
    return str(jid)


def _set_stage(session_factory, jid: _uuid.UUID, stage: str,
               *, done: int | None = None, total: int | None = None) -> None:
    """Обновляет стадию и heartbeat короткоживущей сессией."""
    values: dict = {"stage": stage,
                    "last_seen_at": datetime.now(timezone.utc)}
    if done is not None:
        values["scenes_done"] = done
    if total is not None:
        values["scenes_total"] = total
    with session_factory() as s:
        s.execute(update(ClipJob).where(ClipJob.id == jid).values(**values))
        s.commit()


async def run_clip_job(job_id: str, draft_id: str, *,
                       debug_scenes: int | None = None,
                       session_factory=get_session) -> None:
    """Собирает клип и доставляет ссылку.

    Args:
        job_id: идентификатор ClipJob.
        draft_id: идентификатор SongDraft.
        debug_scenes: ограничение числа сцен для отладки.
        session_factory: фабрика сессий.
    """
    jid = _uuid.UUID(job_id)
    did = _uuid.UUID(draft_id)
    photo_path = None
    try:
        with session_factory() as s:
            draft = s.get(SongDraft, did)
            job = s.get(ClipJob, jid)
            lyrics = draft.lyrics or ""
            title = draft.title or "Песня"
            event = draft.event
            track = draft.track_path
            photo_path = job.photo_path
            contact = job.contact
            contact_kind = job.contact_kind

        _set_stage(session_factory, jid, "storyboard")
        script = song_to_script(lyrics, title=title, event=event,
                                limit=debug_scenes)
        _set_stage(session_factory, jid, "frames",
                   total=len(script.beats), done=0)

        frames = await build_frames(script, photo_path=photo_path)

        _set_stage(session_factory, jid, "video")

        def _progress(done: int, total: int) -> None:
            _set_stage(session_factory, jid, "video", done=done, total=total)

        videos = await render_scenes(frames, video_fn=generate_video_grok,
                                     on_progress=_progress,
                                     cache_dir=str(CLIP_DIR / job_id / "cache"))

        _set_stage(session_factory, jid, "assembly")
        path = await assemble_clip(videos, music_path=track, script=script,
                                   job_id=job_id)

        _drop_photo(photo_path)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="done", stage="done", clip_path=path, photo_path=None,
                finished_at=datetime.now(timezone.utc)))
            s.commit()

        _set_stage(session_factory, jid, "delivery")
        await deliver_clip(job_id, contact=contact, kind=contact_kind)
    except Exception as exc:
        logger.exception("clip job {} упал", job_id)
        _drop_photo(photo_path)
        with session_factory() as s:
            s.execute(update(ClipJob).where(ClipJob.id == jid).values(
                status="failed", stage="failed", photo_path=None,
                error_msg=str(exc)[:512],
                finished_at=datetime.now(timezone.utc)))
            s.commit()


def sanate_stale_clip_jobs(stale_after_minutes: int = 90, *,
                           session_factory=get_session) -> int:
    """Закрывает задачи, не пережившие рестарт сервиса.

    Args:
        stale_after_minutes: порог молчания heartbeat.
        session_factory: фабрика сессий.

    Returns:
        Число закрытых задач.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(ClipJob)
            .where(ClipJob.status == "running")
            .where(ClipJob.last_seen_at < threshold)
            .values(status="failed", stage="failed",
                    finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт"))
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Clip sanation: {} зависших задач → failed", count)
    return count
