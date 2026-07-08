"""API Сценариста: генерация вариантов, human-gate (выбор/правка/лирика), запуск.

Тонкая обёртка над screenwriter_graph и script_repo (паттерн content.py:
эндпоинты оркеструют, вся логика — в графе/репозитории).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.agents.content.factory.mode_registry import MODES
from backend.agents.content.factory.screenwriter_graph import run as screenwriter_run
from backend.agents.content.factory.script_repo import (
    choose_script, patch_script, set_lyrics_final,
)
from backend.db import session as _session_module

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
    return {
        "variant_group": out["variant_group"],
        "scripts": [s.model_dump() for s in out["scripts"]],
    }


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
