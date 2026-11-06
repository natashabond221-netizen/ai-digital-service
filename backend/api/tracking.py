"""Публичные ссылки письма по разбору: /t/o (открыто ≈) и /t/c (перешёл).

Без авторизации: их открывает почтовик заказчика. На api.aidigitalservice.ru
это `location /` — правка nginx не нужна. Telegram — только первый клик по
каждой ссылке; открытие не шлём (решение Михаила 05.11).
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.db.models import Prospect, ProspectEvent
from backend.services.link_shortener import _is_bot_preview
from backend.services.notify import send_telegram_alert
from backend.services.prospect_tracking import record

router = APIRouter(prefix="/t", tags=["tracking"], include_in_schema=False)

_GIF = base64.b64decode("R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7")
# Мессенджер открывает ссылку сам, чтобы нарисовать превью: пока текст в поле ввода и сразу
# после отправки. 06.11 такие «клики» шли каждые 2 минуты в ритме отправок Михаила.
PREVIEW_WINDOW = timedelta(minutes=3)
_NO_CACHE = {"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"}


def _by_token(db: Session, token: str) -> Prospect | None:
    """Разбор по метке письма."""
    return db.scalars(select(Prospect).where(Prospect.track_token == token)).first()


@router.get("/o/{token}.gif")
def opened(token: str, db: Session = Depends(get_db)) -> Response:
    """Картинка 1×1: пишет «открыто ≈». Картинку отдаёт всегда — письмо не ломается."""
    p = _by_token(db, token)
    if p is not None:
        try:
            record(db, p.id, "opened")
        except Exception as exc:  # noqa: BLE001 — учёт не ломает письмо
            logger.error("трекинг: не записал открытие {}: {!r}", token, exc)
            db.rollback()
    return Response(_GIF, media_type="image/gif", headers=_NO_CACHE)


@router.get("/c/{token}/{n}")
def clicked(token: str, n: int, request: Request, background: BackgroundTasks,
            db: Session = Depends(get_db)) -> RedirectResponse:
    """Редирект на n-ю ссылку письма; клик человека пишет «перешёл».

    Raises:
        HTTPException: 404 — нет письма с такой меткой или ссылки с таким номером.
    """
    p = _by_token(db, token)
    letters = (p.letters or {}) if p else {}
    # Ссылка из мессенджер-текста работает и до отметки «отправил».
    links = (letters.get("sent") or {}).get("links") or (letters.get("messenger") or {}).get("links") or []
    if not 0 <= n < len(links):
        raise HTTPException(status_code=404, detail="Ссылка не найдена")
    url = links[n]
    ua = request.headers.get("user-agent", "")
    sent_at = (letters.get("sent") or {}).get("at")
    early = not sent_at or datetime.now(timezone.utc) - datetime.fromisoformat(sent_at) < PREVIEW_WINDOW
    if not _is_bot_preview(ua) and early:
        try:  # превью мессенджера: в журнал, но не «перешёл» и не в Telegram
            record(db, p.id, "preview", {"n": n, "ua": ua[:300]})
        except Exception as exc:  # noqa: BLE001
            logger.error("трекинг: не записал превью {}: {!r}", token, exc)
            db.rollback()
    elif not _is_bot_preview(ua):
        try:
            first = not any((e.detail or {}).get("n") == n for e in db.scalars(
                select(ProspectEvent).where(ProspectEvent.prospect_id == p.id, ProspectEvent.kind == "clicked")))
            record(db, p.id, "clicked", {"n": n, "url": url, "ua": ua[:300]})
            if first:
                background.add_task(send_telegram_alert,
                                    f"🔗 {p.name} перешёл по ссылке из письма: {url}")
        except Exception as exc:  # noqa: BLE001 — учёт не ломает переход
            logger.error("трекинг: не записал клик {}: {!r}", token, exc)
            db.rollback()
    # 302, а не 301: каждый переход должен доходить до нас.
    return RedirectResponse(url=url, status_code=302)
