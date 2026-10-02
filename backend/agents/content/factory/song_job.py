"""Фоновый song-job Studio: Suno custom-mode + скачивание трека.

create_song_job — заводит running-job. run_song_job — работник для
BackgroundTasks: генерит песню через Suno, качает mp3, пишет track_path в
draft и job, ставит статус/стадии. Graceful: сбой Suno → status=failed,
текст песни в draft.lyrics НЕ теряется.
"""
from __future__ import annotations

import uuid as _uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import update

from backend.agents.content.factory import media_config as cfg
from backend.agents.content.factory.media_clients import (
    MediaClientError, generate_song_suno,
)
from backend.agents.content.factory.media_nodes import _download
from backend.agents.content.factory.song_tagger import song_tagger_node
from backend.core.llm_router import router as default_router
from backend.db.models import SongDraft, SongJob
from backend.db.session import get_session


async def _download_track(url: str) -> str:
    """Качает готовый mp3 песни в media-каталог, возвращает путь.

    Args:
        url: audioUrl от Suno.

    Returns:
        Локальный путь к скачанному mp3.
    """
    dest = cfg.MEDIA_DIR / "song" / f"{_uuid.uuid4()}.mp3"
    await _download(url, dest)
    return str(dest)


def create_song_job(draft_id: str, *, session_factory=get_session) -> str:
    """Создаёт running song-job, возвращает job_id."""
    jid = _uuid.uuid4()
    with session_factory() as s:
        s.add(SongJob(id=jid, status="running",
                      draft_id=_uuid.UUID(draft_id), stage="queued"))
        s.commit()
    return str(jid)


def _set_stage(session_factory, jid: _uuid.UUID, stage: str) -> None:
    with session_factory() as s:
        s.execute(update(SongJob).where(SongJob.id == jid)
                  .values(stage=stage, last_seen_at=datetime.now(timezone.utc)))
        s.commit()


async def run_song_job(job_id: str, draft_id: str, *,
                       session_factory=get_session) -> None:
    """Работник: Suno-песня → mp3 → track_path в draft+job. Graceful."""
    jid, did = _uuid.UUID(job_id), _uuid.UUID(draft_id)
    with session_factory() as s:
        draft = s.get(SongDraft, did)
        lyrics = draft.lyrics or ""
        genre = draft.genre
        event = draft.event
        title = draft.title or event
        vocal_gender = draft.vocal_gender
        vocal_timbre = draft.vocal_timbre
        mood = draft.mood or ""
        sound = draft.sound
    style = cfg.GENRE_STYLES.get(genre, cfg.GENRE_STYLE_FALLBACK)
    extra = []
    # Настроение — ПЕРВЫМ после жанра: Suno слушает начало style сильнее
    # хвоста, а прод 10.09 показал, что жанр без него перекрывает всё.
    mood_tag = cfg.mood_style_tag(mood)
    if mood_tag:
        extra.append(mood_tag)
    if vocal_timbre and vocal_timbre in cfg.VOCAL_TIMBRE_TAGS:
        extra.append(cfg.VOCAL_TIMBRE_TAGS[vocal_timbre])
    if vocal_gender == "mixed":
        extra.append(cfg.VOCAL_MIXED_TAG)
    # Ручки «Звучание» — после жанра, настроения и голоса: они уточняют
    # аранжировку, а не спорят с жанром за начало строки.
    extra += cfg.sound_style_tags(sound)
    if extra:
        style = cfg.fit_style(f"{style}, {', '.join(extra)}")
    festive = (sound or {}).get("festive") or "none"
    try:
        _set_stage(session_factory, jid, "tagging")
        try:
            tagged = (await song_tagger_node(
                lyrics, genre=genre, festive=festive,
                router=default_router))["tagged_lyrics"]
        except Exception as e:  # noqa: BLE001 — теггер не критичен
            logger.warning("song_job {} tagger down ({}), фолбэк на чистый текст",
                           job_id, e)
            tagged = lyrics
        _set_stage(session_factory, jid, "suno")
        song = await generate_song_suno(
            lyrics=tagged, style=style, title=title,
            callback_url=cfg.SUNO_CALLBACK_URL, model=cfg.SUNO_MODEL,
            max_wait=cfg.SONG_MAX_WAIT, poll_interval=cfg.SONG_POLL,
            vocal_gender=vocal_gender,
            style_weight=cfg.sound_style_weight(sound))
        tracks = song.tracks
        _set_stage(session_factory, jid, "download")
        path = await _download_track(tracks[0]["url"])   # критичный первый
        path2 = None
        if len(tracks) > 1:
            try:
                path2 = await _download_track(tracks[1]["url"])  # best-effort
            except Exception as e:  # noqa: BLE001
                logger.warning("song_job {} второй трек не скачался: {}", job_id, e)
        with session_factory() as s:
            s.execute(update(SongDraft).where(SongDraft.id == did)
                      # id ИМЕННО того трека, что лёг в track_path: клип
                      # берёт по ним таймкоды, а у второго трека своя длина
                      # и свои тайминги.
                      .values(track_path=path, track_path_2=path2,
                              suno_task_id=song.task_id,
                              suno_audio_id=tracks[0]["audio_id"]))
            s.execute(update(SongJob).where(SongJob.id == jid)
                      .values(status="done", stage="done", track_path=path,
                              finished_at=datetime.now(timezone.utc)))
            s.commit()
        logger.info("song_job {} done: {} (+2й: {})", job_id, path, bool(path2))
    except Exception as e:  # noqa: BLE001
        logger.warning("song_job {} failed: {}", job_id, e)
        with session_factory() as s:
            s.execute(update(SongJob).where(SongJob.id == jid)
                      .values(status="failed", stage="failed",
                              error_msg=str(e)[:512],
                              finished_at=datetime.now(timezone.utc)))
            s.commit()


def sanate_stale_song_jobs(
    stale_after_minutes: int = 25, *, session_factory=get_session,
) -> int:
    """Закрыть зависшие running song-job'ы на старте FastAPI.

    last_seen_at старше порога → процесс мёртв (сервер перезапущен).

    Args:
        stale_after_minutes: порог в минутах.
        session_factory: фабрика сессии.

    Returns:
        Число исправленных строк.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(SongJob)
            .where(SongJob.status == "running")
            .where(SongJob.last_seen_at < threshold)
            .values(status="failed", stage="failed",
                    finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт")
        )
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Song sanation: %d stale jobs → failed", count)
    return count
