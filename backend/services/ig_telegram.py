"""Посты Instagram в чате Михаила: превью, «✅ Опубликовать», правка подписи ответом (спека 2026-11-18).

Кнопка — единственный путь к публикации: она ставит `approved`, публикует инструмент MCP
`aids-instagram.ig_publish` (он сам ещё раз проверяет статус). Публикация идёт фоном: Instagram
обрабатывает видео до пары минут, а Telegram ждёт ответа на вебхук недолго.
"""
from __future__ import annotations

import asyncio
import re
import uuid

from loguru import logger
from sqlalchemy import select

import backend.db.session as session_module
from backend.core.settings import settings
from backend.db.models import IgPost
from backend.mcp import instagram as mcp_ig
from backend.services.notify import send_telegram_message
from backend.services.prospect_telegram import _answer_callback
from backend.services.tg_topics import is_mikhail, work_chat

TAG_RE = re.compile(r"\big ([0-9a-f]{8})\b")
KIND_RU = {"reel": "Рилс", "carousel": "Карусель", "image": "Фото"}
CAPTION_MAX = 2200            # предел подписи Instagram
_tasks: set[asyncio.Task] = set()   # ссылки на фоновые публикации, чтобы их не съел GC


def admin_chat() -> str:
    """Рабочий чат Михаила (группа с темами или личный)."""
    return work_chat()


def draft_text(post: IgPost) -> str:
    """Сообщение-превью: что публикуем, ссылки на файлы, подпись и метка для правки ответом."""
    slides = len(post.media)
    head = KIND_RU.get(post.kind, post.kind) + (f", {slides} слайдов" if post.kind == "carousel" else "")
    links = "\n".join(f"{i}. {m['url']}" for i, m in enumerate(post.media, 1))
    collab = f"\nСоавторы: {', '.join('@' + c for c in post.collaborators)}" if post.collaborators else ""
    return (f"📸 Пост в Instagram на одобрение — {head} (ig {str(post.id)[:8]})\n\n"
            f"Файлы:\n{links}{collab}\n\nПодпись:\n{post.caption}\n\n"
            "Поправить подпись — ответьте на это сообщение новым текстом.")


def _buttons(post_id: str, retry: bool = False) -> list[list[dict]]:
    first = ({"text": "🔁 Ещё раз", "callback_data": f"ig:pub:{post_id}"} if retry
             else {"text": "✅ Опубликовать", "callback_data": f"ig:pub:{post_id}"})
    return [[first, {"text": "✖️ Отмена", "callback_data": f"ig:no:{post_id}"}]]


async def send_draft(post_id: str) -> bool:
    """Шлёт Михаилу пост на одобрение. True — Telegram принял сообщение."""
    with session_module.SessionLocal() as db:
        post = db.get(IgPost, uuid.UUID(post_id))
        text = draft_text(post)
    return await send_telegram_message(admin_chat(), text, buttons=_buttons(post_id), topic="instagram")


def _set_status(post_id: str, allowed: tuple[str, ...], new: str) -> bool:
    """Меняет статус, только если пост в одном из `allowed`. True — поменяли."""
    with session_module.SessionLocal() as db:
        post = db.get(IgPost, uuid.UUID(post_id))
        if post is None or post.status not in allowed:
            return False
        post.status = new
        db.commit()
        return True


async def _publish_and_report(post_id: str) -> None:
    """Фоном: публикация через MCP и итог Михаилу (ссылка или причина с кнопкой «Ещё раз»)."""
    chat = admin_chat()
    try:
        out = await mcp_ig.call_tool("ig_publish", {"post_id": post_id})
    except mcp_ig.ToolFailed as exc:
        await send_telegram_message(chat, f"❌ Instagram не принял пост (ig {post_id[:8]}): {exc}",
                                    buttons=_buttons(post_id, retry=True))
        return
    except Exception as exc:  # noqa: BLE001 — Михаил должен узнать, что пост не вышел
        logger.exception("instagram: публикация {} упала: {}", post_id, exc)
        await send_telegram_message(chat, f"❌ Публикация упала у меня (ig {post_id[:8]}) — посмотрю журнал.")
        return
    await send_telegram_message(chat, f"✅ Опубликовано: {out.get('permalink') or 'ссылку Instagram не отдал'}")


async def handle_ig_callback(cb: dict) -> None:
    """Кнопки ig:pub / ig:no под постом. Только из чата Михаила."""
    from_id = str((cb.get("from") or {}).get("id") or "")
    msg_chat = str(((cb.get("message") or {}).get("chat") or {}).get("id") or "")
    if not is_mikhail(from_id, msg_chat):
        logger.warning("instagram: кнопка не из чата Михаила ({})", from_id)
        await _answer_callback(cb.get("id", ""), "Нет доступа")
        return
    parts = (cb.get("data") or "").split(":")
    if len(parts) != 3 or parts[1] not in ("pub", "no"):
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    post_id = parts[2]
    try:
        uuid.UUID(post_id)
    except ValueError:
        await _answer_callback(cb.get("id", ""), "Кнопка устарела")
        return
    if parts[1] == "no":
        done = _set_status(post_id, ("draft", "failed"), "cancelled")
        await _answer_callback(cb.get("id", ""), "Отменил" if done else "Пост уже не ждёт решения")
        return
    if not _set_status(post_id, ("draft", "failed"), "approved"):
        await _answer_callback(cb.get("id", ""), "Пост уже опубликован или отменён")
        return
    await _answer_callback(cb.get("id", ""), "Публикую — до пары минут")
    task = asyncio.create_task(_publish_and_report(post_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def handle_caption_reply(msg: dict) -> bool:
    """Ответ Михаила на превью поста новым текстом = новая подпись. True — сообщение было наше."""
    replied = (msg.get("reply_to_message") or {}).get("text") or ""
    m = TAG_RE.search(replied) if replied.startswith("📸") else None
    text = (msg.get("text") or "").strip()
    if not m or not text:
        return False
    chat = admin_chat()
    with session_module.SessionLocal() as db:
        post = next((p for p in db.scalars(select(IgPost).where(IgPost.status.in_(("draft", "failed"))))
                     if str(p.id).startswith(m.group(1))), None)
        if post is None:
            await send_telegram_message(chat, "Этот пост уже опубликован или отменён — подпись не меняю.")
            return True
        if len(text) > CAPTION_MAX:
            await send_telegram_message(chat, f"Подпись длиннее {CAPTION_MAX} знаков — Instagram её не примет. "
                                              "Сократите и пришлите ещё раз.")
            return True
        post.caption = text
        db.commit()
        post_id = str(post.id)
    await send_telegram_message(chat, "✏️ Подпись обновил. Вот пост целиком:")
    await send_draft(post_id)
    return True
