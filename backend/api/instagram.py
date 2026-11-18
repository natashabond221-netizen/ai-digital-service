"""Посты Instagram: приём черновика → Михаилу в Telegram на одобрение (спека 2026-11-18).

Путь под /leads — nginx закрывает его паролем панели (basic auth), как разборы заказчиков.
Файлы сюда не загружаются: черновик несёт публичные ссылки, Instagram скачивает их сам
(на api.* nginx пропускает тело до 10 МБ, а рилс весит десятки).
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from loguru import logger
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import IgPost
from backend.api.leads import get_db
from backend.services import ig_telegram

router = APIRouter(prefix="/leads/instagram", tags=["instagram"])


class Slide(BaseModel):
    """Один файл поста: публичная https-ссылка и тип."""

    url: str
    type: Literal["video", "image"]

    @field_validator("url")
    @classmethod
    def _https(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("ссылка на файл должна быть https:// — Instagram скачивает её сам")
        return v


class PostIn(BaseModel):
    """Черновик поста. reel — одно видео, image — одна картинка JPEG, carousel — 2–10 слайдов."""

    kind: Literal["reel", "carousel", "image"]
    caption: str = Field(default="", max_length=ig_telegram.CAPTION_MAX)
    media: list[Slide]
    cover_url: str | None = None
    collaborators: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def _shape(self) -> "PostIn":
        n = len(self.media)
        if self.kind == "carousel" and not 2 <= n <= 10:
            raise ValueError("в карусели от 2 до 10 слайдов")
        if self.kind == "reel" and (n != 1 or self.media[0].type != "video"):
            raise ValueError("рилс — ровно одно видео")
        if self.kind == "image" and (n != 1 or self.media[0].type != "image"):
            raise ValueError("фото — ровно одна картинка")
        return self


class PostOut(BaseModel):
    """Пост и его состояние."""

    id: str
    kind: str
    status: str
    caption: str
    permalink: str | None = None
    error: str | None = None
    telegram: bool | None = None


def _out(p: IgPost, telegram: bool | None = None) -> PostOut:
    return PostOut(id=str(p.id), kind=p.kind, status=p.status, caption=p.caption,
                   permalink=p.permalink, error=p.error, telegram=telegram)


@router.post("/posts", response_model=PostOut)
async def create_post(body: PostIn, db: Session = Depends(get_db)) -> PostOut:
    """Сохраняет черновик и шлёт его Михаилу с кнопкой «✅ Опубликовать». Сам ничего не публикует."""
    post = IgPost(kind=body.kind, caption=body.caption, media=[s.model_dump() for s in body.media],
                  cover_url=body.cover_url, collaborators=[c.lstrip("@") for c in body.collaborators],
                  status="draft")
    db.add(post)
    db.commit()
    db.refresh(post)
    try:
        sent = await ig_telegram.send_draft(str(post.id))
    except Exception as exc:  # noqa: BLE001 — черновик сохранён, кнопку можно прислать повторно
        logger.warning("instagram: превью {} не ушло в Telegram: {}", post.id, exc)
        sent = False
    return _out(post, telegram=sent)


@router.post("/posts/{post_id}/resend", response_model=PostOut)
async def resend(post_id: str, db: Session = Depends(get_db)) -> PostOut:
    """Повторно шлёт превью с кнопками (если сообщение потерялось)."""
    try:
        post = db.get(IgPost, uuid.UUID(post_id))
    except ValueError:
        post = None
    if post is None:
        raise HTTPException(status_code=404, detail="пост не найден")
    return _out(post, telegram=await ig_telegram.send_draft(post_id))


@router.get("/posts", response_model=list[PostOut])
def list_posts(limit: int = 20, db: Session = Depends(get_db)) -> list[PostOut]:
    """Последние посты — посмотреть статус и ссылку."""
    rows = db.scalars(select(IgPost).order_by(IgPost.created_at.desc()).limit(min(limit, 100)))
    return [_out(p) for p in rows]
