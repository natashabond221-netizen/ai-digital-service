"""API Сценариста: генерация вариантов, human-gate (выбор/правка/лирика), запуск.

Тонкая обёртка над screenwriter_graph и script_repo (паттерн content.py:
эндпоинты оркеструют, вся логика — в графе/репозитории).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

import uuid

from backend.agents.content.factory.generator_graph import run_full as generator_run_full
from backend.agents.content.factory.mode_registry import MODES
from backend.agents.content.factory.production_graph import run as director_run
from backend.agents.content.factory.screenwriter_graph import run as screenwriter_run
from backend.agents.content.factory.script_repo import (
    choose_script, effective_script, patch_script, set_lyrics_final,
)
from backend.db import session as _session_module
from backend.db.models import ContentScript, Storyboard

router = APIRouter(prefix="/screenwriter", tags=["screenwriter"])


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
    return _scripts_payload(out)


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


@router.post("/scripts/{script_id}/produce")
async def produce(script_id: str, db: Session = Depends(get_db)) -> dict:
    """Запускает производство ролика из выбранного сценария.

    Режиссёр раскладывает Script в раскадровку → storyboard → approve →
    линия B2 (генерация+монтаж). Для music_clip lyrics_final уже зафиксирована,
    трек генерится внутри B2 (ведёт клип).

    Args:
        script_id: UUID выбранного (chosen) варианта.
        db: сессия БД.

    Returns:
        dict с storyboard_id, final_video_path, draft_id.

    Raises:
        HTTPException 404: вариант не найден.
    """
    row = db.get(ContentScript, uuid.UUID(script_id))
    if row is None:
        raise HTTPException(status_code=404, detail="Сценарий не найден")
    script = effective_script(row)
    # niche для универсальных режимов — сам режим (у клипа/мультфильма ниши нет)
    niche = script.mode
    # 1) Режиссёр: Script → раскадровка (persist draft внутри графа)
    dstate = await director_run(
        niche=niche, forced_topic=script.topic, script=script,
        aspect_ratio=script.aspect_ratio, subtitles_enabled=False)
    storyboard_id = dstate.get("storyboard_id")
    if storyboard_id is None:
        raise HTTPException(status_code=500, detail="Режиссёр не создал раскадровку")
    # 2) storyboard draft → approved (линия B2 читает только approved)
    sb = db.get(Storyboard, uuid.UUID(storyboard_id))
    if sb is not None:
        sb.status = "approved"
        db.commit()
    # 3) линия B2: генерация + монтаж (mode ведёт music_clip-ветку)
    gstate = await generator_run_full(
        niche=niche, storyboard_id=storyboard_id,
        aspect_ratio=script.aspect_ratio, mode=script.mode)
    # 4) замкнуть скрипт на storyboard
    row2 = db.get(ContentScript, uuid.UUID(script_id))
    if row2 is not None:
        row2.status = "produced"
        row2.storyboard_id = uuid.UUID(storyboard_id)
        db.commit()
    return {
        "storyboard_id": storyboard_id,
        "final_video_path": gstate.get("final_video_path"),
        "draft_id": gstate.get("draft_id"),
    }
