"""API панели контентщика: пошаговая генерация текста/картинки/видео.

Тонкая обёртка над узлами агента (backend.agents.content.nodes). Узлы БД не
трогают — запись/UPDATE content_drafts делает эндпоинт через свой db.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.content.config import NICHES, RUBRICS
from backend.agents.content.nodes import generate_text_node
from backend.agents.content.rotation import next_pair
from backend.core.llm_router import LLMChainExhaustedError, router as default_router
from backend.db import session as _session_module
from backend.db.models import ContentDraft

router = APIRouter(prefix="/content", tags=["content"])


def get_db() -> Session:
    """FastAPI-зависимость: открывает сессию на запрос, закрывает по выходу."""
    db = _session_module.SessionLocal()
    try:
        yield db
    finally:
        db.close()


class TextIn(BaseModel):
    """Входные параметры для создания текстового черновика."""

    rubric: str | None = None
    niche: str | None = None


class TextOut(BaseModel):
    """Ответ эндпоинта создания текстового черновика."""

    draft_id: str
    rubric: str
    niche: str
    post_text: str
    image_path: str | None
    video_path: str | None
    video_status: str


def _empty_state(rubric: str, niche: str) -> dict:
    """Собирает ContentState с нужными rubric/niche, остальное — пусто.

    Args:
        rubric: рубрика поста.
        niche: ниша.

    Returns:
        Словарь-состояние для передачи в узел generate_text_node.
    """
    return {
        "trigger": "manual", "forced_rubric": rubric, "forced_niche": niche,
        "rubric": rubric, "niche": niche, "post_text": "", "image_path": None,
        "video_path": None, "video_status": "skipped", "draft_id": None,
        "errors": [], "kie_task_ids": {},
    }


@router.post("/draft/text", response_model=TextOut)
async def create_text(body: TextIn, db: Session = Depends(get_db)) -> TextOut:
    """Создаёт черновик с текстом поста (старт пошаговой генерации).

    Args:
        body: rubric/niche (опционально; пусто → авто-ротация по COUNT).
        db: сессия БД.

    Returns:
        TextOut с draft_id и текстом.

    Raises:
        HTTPException 503: LLM недоступен.
    """
    rubric, niche = body.rubric, body.niche
    if not rubric or not niche:
        step = db.execute(select(func.count()).select_from(ContentDraft)).scalar() or 0
        rubric, niche = next_pair(step)
    state = _empty_state(rubric, niche)
    try:
        result = await generate_text_node(state, router=default_router)
    except LLMChainExhaustedError as e:
        logger.warning("content text LLM down: {}", e)
        raise HTTPException(status_code=503, detail="LLM недоступен, попробуйте позже")
    draft = ContentDraft(
        id=uuid.uuid4(), rubric=rubric, niche=niche,
        post_text=result["post_text"], video_status="skipped", status="review",
    )
    db.add(draft)
    db.commit()
    return TextOut(
        draft_id=str(draft.id), rubric=rubric, niche=niche,
        post_text=result["post_text"], image_path=None, video_path=None,
        video_status="skipped",
    )
