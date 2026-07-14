"""Персистентность раскадровки: мост между B1, человеком и B2.

VideoBrief хранится как JSONB (model_dump ↔ model_validate). save — status
draft; load_approved читает approved и переводит в in_production (защита от
двойного прогона); mark_produced замыкает на content_drafts.
"""
from __future__ import annotations

import uuid

from loguru import logger
from sqlalchemy import select

from backend.agents.content.factory.schemas import VideoBrief
from backend.db.models import Storyboard
from backend.db.session import get_session


def save_storyboard(
    *, session_factory=get_session, niche: str, topic: str, plan_id: str | None,
    video_provider: str, subtitles_enabled: bool, brief: VideoBrief,
    scene_prompts: list[dict], image_provider: str = "kie",
    video_provider_platform: str = "kie", audio_provider: str = "kie",
    video_model: str = "wan-2.6",
) -> str:
    """Пишет раскадровку (status=draft), возвращает str(id).

    Args:
        session_factory: фабрика синхронной сессии.
        niche: ниша.
        topic: тема ролика.
        plan_id: ссылка на content_plan (или None).
        video_provider: провайдер немых text-to-video сцен (veo | seedance).
        subtitles_enabled: нужны ли субтитры.
        brief: валидированный VideoBrief от B1.
        scene_prompts: список provider-промптов сцен от B1.
        image_provider: провайдер кадров (kie | openrouter).
        video_provider_platform: платформа видео-сцен (kie | openrouter).
        audio_provider: провайдер озвучки (kie | openrouter).
        video_model: модель видео (wan-2.6 | seedance-1-5-pro | ...).

    Returns:
        Строковый UUID сохранённой раскадровки.
    """
    sid = uuid.uuid4()
    row = Storyboard(
        niche=niche, topic=topic,
        plan_id=uuid.UUID(plan_id) if plan_id else None,
        video_provider=video_provider, subtitles_enabled=subtitles_enabled,
        image_provider=image_provider,
        video_provider_platform=video_provider_platform,
        audio_provider=audio_provider, video_model=video_model,
        brief=brief.model_dump(), scene_prompts=scene_prompts, status="draft")
    row.id = sid
    with session_factory() as s:
        s.add(row)
        s.commit()
    # логируем локальный sid, НЕ row.id: после commit объект detached
    # (expire-on-commit) и обращение к row.id вне сессии даёт DetachedInstanceError.
    logger.info("storyboard saved: {} niche={} status=draft", sid, niche)
    return str(sid)


def load_approved(
    *, session_factory=get_session, niche: str, storyboard_id: str | None = None,
) -> dict | None:
    """Читает approved-раскадровку, переводит в in_production.

    Args:
        session_factory: фабрика сессии.
        niche: ниша.
        storyboard_id: явный id раскадровки (или None → первая approved ниши).

    Returns:
        dict с восстановленным VideoBrief или None, если approved нет.
    """
    with session_factory() as s:
        stmt = select(Storyboard).where(Storyboard.status == "approved")
        if storyboard_id:
            stmt = stmt.where(Storyboard.id == uuid.UUID(storyboard_id))
        else:
            stmt = stmt.where(Storyboard.niche == niche)
        row = s.execute(stmt.limit(1)).scalars().first()
        if row is None:
            return None
        row.status = "in_production"
        result = {
            "id": str(row.id), "niche": row.niche, "topic": row.topic,
            "video_provider": row.video_provider,
            "subtitles_enabled": row.subtitles_enabled,
            "image_provider": row.image_provider,
            "video_provider_platform": row.video_provider_platform,
            "audio_provider": row.audio_provider, "video_model": row.video_model,
            "brief": VideoBrief.model_validate(row.brief),
            "scene_prompts": list(row.scene_prompts),
        }
        s.commit()
    logger.info("storyboard loaded approved→in_production: {}", result["id"])
    return result


def mark_produced(
    *, session_factory=get_session, storyboard_id: str, draft_id: str,
) -> None:
    """Проставляет status=produced и draft_id после сборки ролика.

    Args:
        session_factory: фабрика сессии.
        storyboard_id: id раскадровки.
        draft_id: id созданного content_drafts.
    """
    with session_factory() as s:
        row = s.execute(
            select(Storyboard).where(Storyboard.id == uuid.UUID(storyboard_id))
        ).scalars().first()
        if row is not None:
            row.status = "produced"
            row.draft_id = uuid.UUID(draft_id)
            s.commit()
    logger.info("storyboard produced: {} draft={}", storyboard_id, draft_id)
