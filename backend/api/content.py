"""API панели контентщика: пошаговая генерация текста/картинки/видео.

Тонкая обёртка над узлами агента (backend.agents.content.nodes). Узлы БД не
трогают — запись/UPDATE content_drafts делает эндпоинт через свой db.
"""
from __future__ import annotations

import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.agents.content.config import MEDIA_DIR
from backend.agents.content.nodes import generate_image_node, generate_text_node, generate_video_node
from backend.agents.content.rotation import next_pair
from backend.core.llm_router import LLMChainExhaustedError, router as default_router
from backend.db import session as _session_module
from backend.db.models import ContentDraft

router = APIRouter(prefix="/content", tags=["content"])

_VALID_RATIOS: frozenset[str] = frozenset({"9:16", "16:9", "1:1"})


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


def _load_kie_client():
    """Создаёт KieClient из переменных окружения.

    Returns:
        Настроенный KieClient.
    """
    import os
    from backend.services.kie_client import KieClient
    from backend.agents.content import config as _cfg
    return KieClient(base_url=_cfg.KIE_BASE_URL, api_key=os.environ["KIE_API_KEY"])


class MediaIn(BaseModel):
    """Входные параметры для генерации медиа."""

    aspect_ratio: str = "9:16"


def _path_to_url(path: str | None) -> str | None:
    """Локальный путь медиа → URL /media/... для браузера.

    Args:
        path: абсолютный путь к файлу.

    Returns:
        URL вида /media/content_drafts/<basename> или None.
    """
    if not path:
        return None
    name = Path(path).name
    return f"/media/content_drafts/{name}"


def _load_draft_state(db: Session, draft_id: str) -> tuple[ContentDraft, dict]:
    """Читает черновик (404 если нет), собирает ContentState из строки.

    Args:
        db: сессия БД.
        draft_id: строковый UUID черновика.

    Returns:
        Кортеж (ContentDraft, state dict).

    Raises:
        HTTPException 404: черновик не найден или невалидный UUID.
    """
    try:
        did = uuid.UUID(draft_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    draft = db.get(ContentDraft, did)
    if draft is None:
        raise HTTPException(status_code=404, detail="Черновик не найден")
    state = {
        "trigger": "manual", "forced_rubric": draft.rubric, "forced_niche": draft.niche,
        "rubric": draft.rubric, "niche": draft.niche, "post_text": draft.post_text,
        "image_path": draft.image_path, "video_path": draft.video_path,
        "video_status": draft.video_status, "draft_id": str(draft.id),
        "errors": [], "kie_task_ids": dict(draft.kie_task_ids or {}),
    }
    return draft, state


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


@router.post("/draft/{draft_id}/image")
async def create_image(draft_id: str, body: MediaIn, db: Session = Depends(get_db)) -> dict:
    """Генерит обложку к черновику. Деградация → ok=false, HTTP 200.

    Args:
        draft_id: id черновика.
        body: aspect_ratio (9:16 | 16:9 | 1:1).
        db: сессия БД.

    Returns:
        Словарь с draft_id, image_path, image_url, ok (и error при деградации).

    Raises:
        HTTPException 404: черновик не найден.
        HTTPException 422: невалидный aspect_ratio.
    """
    if body.aspect_ratio not in _VALID_RATIOS:
        raise HTTPException(status_code=422, detail="Недопустимый формат")
    draft, state = _load_draft_state(db, draft_id)
    result = await generate_image_node(
        state, client=_load_kie_client(), aspect_ratio=body.aspect_ratio)
    image_path = result.get("image_path")
    if image_path:
        draft.image_path = image_path
        draft.kie_task_ids = result.get("kie_task_ids") or draft.kie_task_ids
        db.commit()
        return {"draft_id": draft_id, "image_path": image_path,
                "image_url": _path_to_url(image_path), "ok": True}
    err = "; ".join(result.get("errors", [])) or "generation failed"
    return {"draft_id": draft_id, "image_path": None, "image_url": None,
            "ok": False, "error": err}


@router.post("/draft/{draft_id}/video")
async def create_video(draft_id: str, body: MediaIn, db: Session = Depends(get_db)) -> dict:
    """Генерит Reels к черновику. Деградация → ok=false, HTTP 200.

    Args:
        draft_id: id черновика.
        body: aspect_ratio (9:16 | 16:9 | 1:1).
        db: сессия БД.

    Returns:
        Словарь с draft_id, video_path, video_url, video_status, ok (и error при деградации).

    Raises:
        HTTPException 404: черновик не найден.
        HTTPException 422: невалидный aspect_ratio.
    """
    if body.aspect_ratio not in _VALID_RATIOS:
        raise HTTPException(status_code=422, detail="Недопустимый формат")
    draft, state = _load_draft_state(db, draft_id)
    result = await generate_video_node(
        state, client=_load_kie_client(), aspect_ratio=body.aspect_ratio)
    video_path = result.get("video_path")
    video_status = result.get("video_status", "failed")
    if video_path:
        draft.video_path = video_path
        draft.video_status = video_status
        draft.kie_task_ids = result.get("kie_task_ids") or draft.kie_task_ids
        db.commit()
        return {"draft_id": draft_id, "video_path": video_path,
                "video_url": _path_to_url(video_path), "video_status": video_status,
                "ok": True}
    draft.video_status = "failed"
    db.commit()
    err = "; ".join(result.get("errors", [])) or "generation failed"
    return {"draft_id": draft_id, "video_path": None, "video_url": None,
            "video_status": "failed", "ok": False, "error": err}
