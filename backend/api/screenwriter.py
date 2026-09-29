"""API Сценариста: генерация вариантов, human-gate (выбор/правка/лирика), запуск.

Тонкая обёртка над screenwriter_graph и script_repo (паттерн content.py:
эндпоинты оркеструют, вся логика — в графе/репозитории).
"""
from __future__ import annotations

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

import uuid

from backend.agents.content.factory.mode_registry import MODES
from backend.agents.content.factory.produce_job import (
    create_produce_job, run_generation_after_approve, run_produce_job,
)
from backend.agents.content.factory.screenwriter_graph import run as screenwriter_run
from backend.agents.content.factory.script_repo import (
    choose_script, patch_script, set_lyrics_final,
)
from backend.db import session as _session_module
from backend.db.models import ContentScript, ProduceJob, Storyboard

router = APIRouter(prefix="/screenwriter", tags=["screenwriter"])


def _final_video_url(path: str | None) -> str | None:
    """Локальный путь ролика → HTTP-URL, раздаваемый app.mount('/media').

    media смонтирована как MEDIA_DIR.parent → '/media'. Берём хвост от '/media/'
    (относительный URL: браузер/Streamlit разрешат его от api-хоста).

    Args:
        path: абсолютный локальный путь ролика (или None).

    Returns:
        URL вида '/media/factory/<niche>/<file>.mp4' или None.
    """
    if not path:
        return None
    marker = "/media/"
    idx = path.find(marker)
    if idx != -1:
        return path[idx:]
    return f"/media/{path.lstrip('/')}"


def get_db() -> Session:
    """FastAPI-зависимость: сессия на запрос, закрывается по выходу."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


class ScriptsIn(BaseModel):
    """Вход генерации сценариев."""

    mode: str
    topic: str
    aspect_ratio: str = ""
    icp_pain: str | None = None
    image_provider: str = "kie"
    video_provider_platform: str = "kie"
    audio_provider: str = "kie"
    video_model: str = "wan-2.6"


class ChooseIn(BaseModel):
    """Выбор одного варианта из группы."""

    script_id: str


class PatchIn(BaseModel):
    """Ручная правка полей сценария (пишется в script_edited)."""

    edits: dict


class LyricsIn(BaseModel):
    """Финальная лирика music_clip после ручной правки."""

    lyrics_final: str


@router.post("/scripts")
async def create_scripts(body: ScriptsIn) -> dict:
    """Генерит 3 варианта сценария по теме и режиму.

    Args:
        body: mode, topic, aspect_ratio, опц. icp_pain.

    Returns:
        dict с variant_group и списком scripts (model_dump).

    Raises:
        HTTPException 400: неизвестный режим.
    """
    if body.mode not in MODES:
        raise HTTPException(status_code=400, detail=f"неизвестный режим {body.mode!r}")
    out = await screenwriter_run(
        mode=body.mode, topic=body.topic,
        aspect_ratio=body.aspect_ratio, icp_pain=body.icp_pain)
    _persist_provider_flags(out["variant_group"], body)
    return _scripts_payload(out)


def _persist_provider_flags(
    variant_group: str, body: ScriptsIn, *, session_factory=None,
) -> None:
    """Проставляет 4 флага провайдера на все строки свежесозданной группы.

    Args:
        variant_group: UUID группы вариантов (str).
        body: вход генерации с флагами провайдера.
        session_factory: фабрика сессии (None → SessionLocal); для тестов.
    """
    factory = session_factory or _session_module.SessionLocal
    with factory() as s:
        rows = s.execute(
            select(ContentScript).where(
                ContentScript.variant_group == uuid.UUID(variant_group))
        ).scalars().all()
        for row in rows:
            row.image_provider = body.image_provider
            row.video_provider_platform = body.video_provider_platform
            row.audio_provider = body.audio_provider
            row.video_model = body.video_model
        s.commit()


def _scripts_payload(out: dict) -> dict:
    """Собирает ответ: variant_group + scripts с их id (для выбора в UI).

    Args:
        out: финальный стейт графа (variant_group, script_ids, scripts).

    Returns:
        dict с variant_group и списком {script_id, ...Script}.
    """
    ids = out.get("script_ids", [])
    scripts = []
    for i, s in enumerate(out["scripts"]):
        d = s.model_dump()
        d["script_id"] = ids[i] if i < len(ids) else None
        scripts.append(d)
    return {"variant_group": out["variant_group"], "scripts": scripts}


@router.post("/scripts/{variant_group}/choose")
def choose(variant_group: str, body: ChooseIn) -> dict:
    """Помечает выбранный вариант chosen, остальные — discarded.

    Args:
        variant_group: UUID группы вариантов.
        body: script_id выбранного.

    Returns:
        dict со статусом ok.
    """
    choose_script(variant_group=variant_group, script_id=body.script_id)
    return {"ok": True, "chosen": body.script_id}


@router.patch("/scripts/{script_id}")
def patch(script_id: str, body: PatchIn) -> dict:
    """Записывает ручные правки человека в script_edited.

    Args:
        script_id: UUID варианта.
        body: edits — изменённые поля Script.

    Returns:
        dict со статусом ok.
    """
    patch_script(script_id=script_id, edits=body.edits)
    return {"ok": True}


@router.post("/scripts/{script_id}/lyrics")
def lyrics(script_id: str, body: LyricsIn) -> dict:
    """Фиксирует финальную лирику music_clip (status → lyrics_ready).

    Args:
        script_id: UUID варианта.
        body: lyrics_final — финальный текст песни.

    Returns:
        dict со статусом ok.
    """
    set_lyrics_final(script_id=script_id, lyrics=body.lyrics_final)
    logger.info("lyrics fixed for {}", script_id)
    return {"ok": True}


@router.post("/scripts/{variant_group}/regenerate")
async def regenerate(variant_group: str, body: ScriptsIn) -> dict:
    """Генерит новую группу из 3 вариантов (старую группу оставляем как есть).

    Args:
        variant_group: старая группа (для контекста; новые варианты — своя группа).
        body: mode, topic, aspect_ratio, опц. icp_pain.

    Returns:
        dict с новым variant_group и scripts.

    Raises:
        HTTPException 400: неизвестный режим.
    """
    if body.mode not in MODES:
        raise HTTPException(status_code=400, detail=f"неизвестный режим {body.mode!r}")
    out = await screenwriter_run(
        mode=body.mode, topic=body.topic,
        aspect_ratio=body.aspect_ratio, icp_pain=body.icp_pain)
    return _scripts_payload(out)


@router.post("/scripts/{script_id}/produce", status_code=202)
async def produce(script_id: str, background: BackgroundTasks,
                  approve: bool = False,
                  db: Session = Depends(get_db)) -> dict:
    """Ставит производство ролика в фоновую очередь.

    Возвращает job_id мгновенно; работа идёт в BackgroundTasks. Статус —
    через GET /produce-jobs/{job_id}. Идемпотентно: если для script уже
    есть running-job, возвращает его.

    Args:
        script_id: UUID выбранного варианта.
        background: FastAPI BackgroundTasks.
        approve: True — остановиться на раскадровке и ждать человека
            (генерация сцен платная; смотреть до оплаты дешевле).
        db: сессия БД.

    Returns:
        dict {job_id}.

    Raises:
        HTTPException 404: вариант не найден.
    """
    row = db.get(ContentScript, uuid.UUID(script_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Сценарий не найден")
    existing = db.execute(
        select(ProduceJob)
        .where(ProduceJob.script_id == uuid.UUID(script_id))
        .where(ProduceJob.status == "running")
    ).scalars().first()
    if existing is not None:
        return {"job_id": str(existing.id)}
    job_id = create_produce_job(script_id)
    background.add_task(run_produce_job, job_id, script_id,
                        approve_gate=approve)
    return {"job_id": job_id}


@router.get("/produce-jobs/{job_id}")
def produce_job_status(job_id: str, db: Session = Depends(get_db)) -> dict:
    """Статус фонового produce-job.

    Args:
        job_id: UUID job'а.
        db: сессия БД.

    Returns:
        dict со status/stats/final_video_path/error_msg/временами.

    Raises:
        HTTPException 404: job не найден.
    """
    job = db.get(ProduceJob, uuid.UUID(job_id))
    if job is None:
        raise HTTPException(status_code=404, detail="Job не найден")
    return {
        "status": job.status, "stats": job.stats,
        "final_video_path": job.final_video_path,
        "final_video_url": _final_video_url(job.final_video_path),
        "error_msg": job.error_msg,
        "started_at": job.started_at.isoformat() if job.started_at else None,
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


class ApproveIn(BaseModel):
    """Тело утверждения раскадровки."""

    script_id: str


@router.get("/storyboards/{storyboard_id}")
def get_storyboard(storyboard_id: str, db: Session = Depends(get_db)) -> dict:
    """Отдаёт раскадровку целиком — человеку посмотреть до оплаты генерации.

    Args:
        storyboard_id: UUID раскадровки.
        db: сессия БД.

    Returns:
        dict со status/topic/brief/scene_prompts.

    Raises:
        HTTPException 404: раскадровка не найдена.
    """
    try:
        row = db.get(Storyboard, uuid.UUID(storyboard_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Раскадровка не найдена") from None
    if row is None:
        raise HTTPException(status_code=404, detail="Раскадровка не найдена")
    return {
        "id": str(row.id), "status": row.status, "niche": row.niche,
        "topic": row.topic, "subtitles_enabled": row.subtitles_enabled,
        "brief": row.brief, "scene_prompts": row.scene_prompts,
    }


@router.post("/storyboards/{storyboard_id}/approve", status_code=202)
def approve_storyboard(storyboard_id: str, body: ApproveIn,
                       background: BackgroundTasks,
                       db: Session = Depends(get_db)) -> dict:
    """Человек утвердил раскадровку → запускает платную генерацию.

    Режиссёр уже отработал, повторно не зовём: продолжаем с линии B2.
    Идемпотентно по статусу: approved-раскадровку повторно не запускаем.

    Args:
        storyboard_id: UUID раскадровки.
        body: script_id — сценарий, к которому она относится.
        background: FastAPI BackgroundTasks.
        db: сессия БД.

    Returns:
        dict {job_id}.

    Raises:
        HTTPException 404: раскадровка не найдена.
        HTTPException 409: раскадровка уже утверждена.
    """
    try:
        row = db.get(Storyboard, uuid.UUID(storyboard_id))
    except ValueError:
        raise HTTPException(status_code=404, detail="Раскадровка не найдена") from None
    if row is None:
        raise HTTPException(status_code=404, detail="Раскадровка не найдена")
    if row.status != "draft":
        raise HTTPException(status_code=409,
                            detail=f"Раскадровка уже в статусе {row.status}")
    row.status = "approved"
    db.commit()
    job = db.execute(
        select(ProduceJob)
        .where(ProduceJob.script_id == uuid.UUID(body.script_id))
        .where(ProduceJob.status == "awaiting")
    ).scalars().first()
    job_id = str(job.id) if job is not None else create_produce_job(body.script_id)
    background.add_task(run_generation_after_approve, job_id, body.script_id,
                        storyboard_id=storyboard_id)
    logger.info("storyboard {} утверждена, генерация job {}", storyboard_id, job_id)
    return {"job_id": job_id}
