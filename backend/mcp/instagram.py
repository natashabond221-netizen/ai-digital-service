"""MCP-сервер `aids-instagram` — публикация (спека 2026-11-18) и директ (спека 2026-11-19).

Human-in-the-loop: публикация видна всем и не отматывается. `ig_publish` берёт в работу только
пост в статусе `approved` — его ставит кнопка «✅ Опубликовать» Михаила. Проверка здесь, а не только
в обработчике кнопки: ошибка в вызывающем коде не опубликует пост без кнопки. Переход
approved → publishing атомарный — двойное нажатие не публикует дважды.

Директ — те же правила: `ig_dm_send` отправляет только черновик в статусе `approved` (кнопка
«✅ Отправить»). Без кнопки уходит один текст — утверждённое Михаилом приветствие `GREETING`
(`ig_dm_greet`, один раз на переписку, где мы ещё не писали).
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from loguru import logger
from mcp.server.mcpserver import MCPServer
from sqlalchemy import update

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import IgDmDraft, IgDmThread, IgPost
from backend.services.instagram_graph import GraphError, InstagramGraph

server = MCPServer("aids-instagram")

# Утверждён Михаилом 19.11 — уходит без кнопки. Правка текста = правка кода и ревью.
GREETING = ("Здравствуйте! 👋 Спасибо, что написали. Я делаю ИИ-ассистентов для разных ниш бизнеса. "
            "Расскажите коротко, чем занимается ваш бизнес и что отнимает больше всего вашего времени? ⏳ "
            "Покажу на вашем примере, как это можно делегировать ассистенту 🤖")
WINDOW = timedelta(hours=24)   # Meta: ответить можно в течение 24 ч после сообщения клиента


def utcnow() -> datetime:
    """Текущее время (точка подмены в тестах)."""
    return datetime.now(timezone.utc)


def aware(at: datetime) -> datetime:
    """SQLite отдаёт время без зоны — считаем его UTC."""
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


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


# --- директ (этап 2) -----------------------------------------------------------------------------


@server.tool()
async def ig_dm_threads(since: str) -> dict[str, Any]:
    """Переписки директа, обновлённые после `since` (ISO), с последними сообщениями. Только чтение."""
    try:
        threads = await _graph().dm_conversations(datetime.fromisoformat(since))
    except GraphError as exc:
        raise ValueError(str(exc)) from exc
    return {"our_id": settings.instagram_user_id,
            "threads": [{**t, "updated_time": t["updated_time"].isoformat(),
                         "messages": [{**m, "created_time": m["created_time"].isoformat()} for m in t["messages"]]}
                        for t in threads]}


@server.tool()
async def ig_dm_greet(conversation_id: str) -> dict[str, Any]:
    """Приветствие GREETING клиенту. СООБЩЕНИЕ ЛИДУ без кнопки — только утверждённый текст,
    один раз и только в переписке, где мы ещё не писали."""
    graph = _graph()
    with session_module.SessionLocal() as db:
        taken = db.execute(update(IgDmThread).where(
            IgDmThread.conversation_id == conversation_id, IgDmThread.greeted_at.is_(None),
            IgDmThread.we_wrote.is_(False)).values(greeted_at=utcnow(), stage="greeted")).rowcount
        db.commit()
        if not taken:
            raise ValueError("приветствие уже было или мы уже писали в этой переписке")
        igsid = db.get(IgDmThread, conversation_id).igsid
    try:
        mid = await graph.dm_send(igsid, GREETING)
    except GraphError as exc:
        with session_module.SessionLocal() as db:   # не ушло — следующий проход попробует снова
            db.execute(update(IgDmThread).where(IgDmThread.conversation_id == conversation_id)
                       .values(greeted_at=None, stage="new"))
            db.commit()
        raise ValueError(str(exc)) from exc
    logger.info("aids-instagram: приветствие в {} ушло", conversation_id[:12])
    return {"conversation_id": conversation_id, "message_id": mid}


@server.tool()
async def ig_dm_send(draft_id: str) -> dict[str, Any]:
    """Отправляет черновик ответа. СООБЩЕНИЕ ЛИДУ: только одобренный кнопкой Михаила (status=approved)."""
    did = uuid.UUID(draft_id)
    graph = _graph()
    with session_module.SessionLocal() as db:
        taken = db.execute(update(IgDmDraft).where(IgDmDraft.id == did, IgDmDraft.status == "approved")
                           .values(status="sending", error=None)).rowcount
        db.commit()
        if not taken:
            raise ValueError("ответ не одобрен Михаилом или уже отправляется")
        d = db.get(IgDmDraft, did)
        text, last_in_at = d.draft, aware(d.last_in_at)
        igsid = db.get(IgDmThread, d.conversation_id).igsid
    if utcnow() - last_in_at > WINDOW:
        _finish_dm(did, [], status="expired", error="окно Meta 24 ч закрыто")
        raise ValueError("окно Meta 24 ч с последнего сообщения клиента закрыто — ответьте в приложении Instagram")
    steps: list[dict[str, Any]] = []
    graph.log = steps.append
    try:
        mid = await graph.dm_send(igsid, text)
    except GraphError as exc:
        _finish_dm(did, steps, status="failed", error=str(exc))
        raise ValueError(str(exc)) from exc
    _finish_dm(did, steps, status="sent", ig_message_id=mid, sent_at=utcnow())
    return {"draft_id": draft_id, "message_id": mid}


def _finish_dm(did: uuid.UUID, steps: list[dict[str, Any]], **fields: Any) -> None:
    """Итог отправки и журнал шагов — в строку черновика."""
    with session_module.SessionLocal() as db:
        d = db.get(IgDmDraft, did)
        d.steps = [*(d.steps or []), *steps]
        for k, v in fields.items():
            setattr(d, k, v)
        db.commit()
