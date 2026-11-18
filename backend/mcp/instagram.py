"""MCP-сервер `aids-instagram` — публикация в Instagram (спека 2026-11-18).

Human-in-the-loop: публикация видна всем и не отматывается. `ig_publish` берёт в работу только
пост в статусе `approved` — его ставит кнопка «✅ Опубликовать» Михаила. Проверка здесь, а не только
в обработчике кнопки: ошибка в вызывающем коде не опубликует пост без кнопки. Переход
approved → publishing атомарный — двойное нажатие не публикует дважды.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from mcp.server.mcpserver import MCPServer
from sqlalchemy import update

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import IgPost
from backend.services.instagram_graph import GraphError, InstagramGraph

server = MCPServer("aids-instagram")


class ToolFailed(RuntimeError):
    """Инструмент вернул ошибку — текст для журнала и ответа Михаилу."""


async def call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Вызывает инструмент сервера в своём процессе.

    Raises:
        ToolFailed: инструмент упал или отказал.
    """
    try:
        result = await server.call_tool(name, args)
    except Exception as exc:  # noqa: BLE001 — mcp 2.x поднимает ошибку инструмента исключением
        raise ToolFailed(str(exc.__cause__ or exc)) from exc
    text = "".join(getattr(c, "text", "") for c in result.content)
    if result.is_error:
        raise ToolFailed(text)
    return json.loads(text) if text else {}


def _graph(log: Any = None) -> InstagramGraph:
    if not (settings.instagram_access_token and settings.instagram_user_id):
        raise ValueError("Instagram не настроен: нет INSTAGRAM_ACCESS_TOKEN / INSTAGRAM_USER_ID")
    return InstagramGraph(settings.instagram_access_token, settings.instagram_user_id,
                          settings.meta_graph_base_url, log=log)


@server.tool()
async def ig_account() -> dict[str, Any]:
    """Логин, подписчики и число публикаций аккаунта — проверка ключа, без побочных эффектов."""
    try:
        return await _graph().account()
    except GraphError as exc:
        raise ValueError(str(exc)) from exc


@server.tool()
async def ig_publish(post_id: str) -> dict[str, Any]:
    """Публикует пост. ПУБЛИЧНО: только пост, одобренный кнопкой Михаила (status=approved)."""
    pid = uuid.UUID(post_id)
    graph = _graph()
    with session_module.SessionLocal() as db:
        taken = db.execute(update(IgPost).where(IgPost.id == pid, IgPost.status == "approved")
                           .values(status="publishing", error=None)).rowcount
        db.commit()
        if not taken:
            raise ValueError("пост не одобрен Михаилом или уже публикуется")
        post = db.get(IgPost, pid)
        kind, caption, collaborators = post.kind, post.caption, list(post.collaborators or [])
        media = [{"url": m["url"], "type": m["type"]} for m in post.media]
        cover = post.cover_url
    steps: list[dict[str, Any]] = []
    graph.log = steps.append
    try:
        out = await graph.publish(kind, media, caption, cover_url=cover, collaborators=collaborators)
    except GraphError as exc:
        _finish(pid, steps, status="failed", error=str(exc))
        logger.warning("aids-instagram: пост {} не опубликован: {}", pid, exc)
        raise ValueError(str(exc)) from exc
    _finish(pid, steps, status="published", ig_media_id=out["id"], permalink=out["permalink"],
            published_at=datetime.now(timezone.utc))
    logger.info("aids-instagram: пост {} опубликован {}", pid, out["permalink"])
    return {"post_id": post_id, **out}


def _finish(pid: uuid.UUID, steps: list[dict[str, Any]], **fields: Any) -> None:
    """Итог публикации и журнал шагов Graph API — в строку поста."""
    with session_module.SessionLocal() as db:
        post = db.get(IgPost, pid)
        post.steps = [*(post.steps or []), *steps]
        for k, v in fields.items():
            setattr(post, k, v)
        db.commit()
