"""Фоновый produce-job контент-фабрики: подсчёт итога + работник.

summarize_produce — чистая: финальный GeneratorState → статус/статистика.
run_produce_job — работник для BackgroundTasks (Task 4).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import update

from backend.agents.content.factory.generator_graph import run_full as generator_run_full
from backend.agents.content.factory.production_graph import run as director_run
from backend.agents.content.factory.script_repo import effective_script
from backend.db.models import ContentScript, ProduceJob, Storyboard
from backend.db.session import get_session


def summarize_produce(gstate: dict) -> dict:
    """Считает итог produce из финального GeneratorState.

    Args:
        gstate: результат generator_run_full (scene_videos, final_video_path,
            storyboard_id).

    Returns:
        dict {status, stats:{scenes_total,scenes_ok,scenes_failed,storyboard_id},
        final_video_path}. status: failed (нет mp4) | done (все сцены ok) |
        done_partial (mp4 есть, часть сцен пуста).
    """
    videos = gstate.get("scene_videos") or []
    total = len(videos)
    failed = sorted(v["index"] for v in videos
                    if not v.get("path") or v.get("status") == "failed")
    ok = total - len(failed)
    final_path = gstate.get("final_video_path")
    stats = {
        "scenes_total": total, "scenes_ok": ok,
        "scenes_failed": failed, "storyboard_id": gstate.get("storyboard_id"),
    }
    if not final_path:
        status = "failed"
    elif failed:
        status = "done_partial"
    else:
        status = "done"
    return {"status": status, "stats": stats, "final_video_path": final_path}


def create_produce_job(script_id: str, *, session_factory=get_session) -> str:
    """Создаёт running produce-job, возвращает job_id.

    Args:
        script_id: UUID выбранного сценария.
        session_factory: фабрика сессии.

    Returns:
        str(job_id) свежесозданной строки в статусе running.
    """
    jid = uuid.uuid4()
    with session_factory() as s:
        s.add(ProduceJob(id=jid, status="running",
                         script_id=uuid.UUID(script_id), stats={}))
        s.commit()
    return str(jid)


def touch_job(job_id: str, *, session_factory=get_session) -> None:
    """Обновляет last_seen_at job (heartbeat против sanation).

    Args:
        job_id: UUID job'а.
        session_factory: фабрика сессии.
    """
    with session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        if job is not None:
            job.last_seen_at = datetime.now(timezone.utc)
            s.commit()


def _finalize(job_id: str, *, session_factory, status: str,
              stats: dict | None = None, final_video_path: str | None = None,
              error_msg: str | None = None) -> None:
    """Проставляет терминальный статус job.

    Args:
        job_id: UUID job'а.
        session_factory: фабрика сессии.
        status: терминальный статус (done|done_partial|failed).
        stats: статистика по сценам (если есть).
        final_video_path: путь к финальному mp4 (если есть).
        error_msg: текст ошибки (обрезается до 512 символов).
    """
    with session_factory() as s:
        job = s.get(ProduceJob, uuid.UUID(job_id))
        if job is None:
            return
        job.status = status
        job.finished_at = datetime.now(timezone.utc)
        if stats is not None:
            job.stats = stats
        if final_video_path is not None:
            job.final_video_path = final_video_path
        if error_msg is not None:
            job.error_msg = error_msg[:512]
        s.commit()


async def run_produce_job(
    job_id: str, script_id: str, *,
    session_factory=get_session,
    director=director_run, generator=generator_run_full,
) -> None:
    """Фоновый прогон produce: Режиссёр → storyboard → линия B2 → финализация.

    Любой сбой → status=failed + error_msg (система не падает).

    Args:
        job_id: id produce-job (running-row уже создан).
        script_id: id выбранного сценария.
        session_factory: фабрика сессии.
        director: production_graph.run (инъекция для тестов).
        generator: generator_graph.run_full (инъекция для тестов).
    """
    try:
        with session_factory() as s:
            row = s.get(ContentScript, uuid.UUID(script_id))
            if row is None:
                _finalize(job_id, session_factory=session_factory,
                          status="failed", error_msg="Сценарий не найден")
                return
            script = effective_script(row)
            # флаги провайдера читаем ДО выхода из сессии (row detached после)
            flags = {
                "image_provider": row.image_provider,
                "video_provider_platform": row.video_provider_platform,
                "audio_provider": row.audio_provider,
                "video_model": row.video_model,
            }
        niche = script.mode
        # 1) Режиссёр → раскадровка. Субтитры везде, кроме music_clip (лирика
        # в кадре — субтитры поверх мешают).
        subtitles_enabled = niche != "music_clip"
        dstate = await director(niche=niche, forced_topic=script.topic,
                                script=script, aspect_ratio=script.aspect_ratio,
                                subtitles_enabled=subtitles_enabled, **flags)
        storyboard_id = dstate.get("storyboard_id")
        if storyboard_id is None:
            _finalize(job_id, session_factory=session_factory, status="failed",
                      error_msg="Режиссёр не создал раскадровку")
            return
        touch_job(job_id, session_factory=session_factory)
        # 2) draft → approved (сбой лукапа не должен ронять весь прогон —
        # генерация (шаг 3) работает по storyboard_id напрямую)
        try:
            with session_factory() as s:
                sb = s.get(Storyboard, uuid.UUID(storyboard_id))
                if sb is not None:
                    sb.status = "approved"
                    s.commit()
        except ValueError:
            logger.warning("produce job {}: storyboard_id {!r} не UUID, "
                           "approve пропущен", job_id, storyboard_id)
        # 3) линия B2 (долгая; heartbeat до старта — генерация одним вызовом)
        touch_job(job_id, session_factory=session_factory)
        gstate = await generator(niche=niche, storyboard_id=storyboard_id,
                                 aspect_ratio=script.aspect_ratio, mode=script.mode)
        # 4) замкнуть скрипт на storyboard
        with session_factory() as s:
            row2 = s.get(ContentScript, uuid.UUID(script_id))
            if row2 is not None:
                row2.status = "produced"
                try:
                    row2.storyboard_id = uuid.UUID(storyboard_id)
                except ValueError:
                    logger.warning("produce job {}: storyboard_id {!r} не UUID, "
                                   "поле не проставлено", job_id, storyboard_id)
                s.commit()
        # 5) итог
        summary = summarize_produce({**gstate, "storyboard_id": storyboard_id})
        _finalize(job_id, session_factory=session_factory,
                  status=summary["status"], stats=summary["stats"],
                  final_video_path=summary["final_video_path"])
    except Exception as e:  # noqa: BLE001 — система не падает
        logger.exception("produce job {} упал", job_id)
        _finalize(job_id, session_factory=session_factory, status="failed",
                  error_msg=str(e))


def sanate_stale_produce_jobs(
    stale_after_minutes: int = 25, *, session_factory=get_session,
) -> int:
    """Закрыть зависшие running produce-job'ы на старте FastAPI.

    Порог с запасом больше времени одной генерации (одна veo-сцена до 10 мин),
    чтобы не убить живую задачу. last_seen_at старше порога → процесс мёртв.

    Args:
        stale_after_minutes: порог в минутах.
        session_factory: фабрика сессии.

    Returns:
        Число исправленных строк.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with session_factory() as s:
        result = s.execute(
            update(ProduceJob)
            .where(ProduceJob.status == "running")
            .where(ProduceJob.last_seen_at < threshold)
            .values(status="failed", finished_at=datetime.now(timezone.utc),
                    error_msg="сервер перезапущен, задача не пережила рестарт")
        )
        s.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Produce sanation: %d stale jobs → failed", count)
    return count
