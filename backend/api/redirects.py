"""Endpoint редиректора /r/{slug} (Sprint 11).

Принимает короткий slug, ищет в `short_links`, делает 302 редирект
на полный Tilda-URL с HMAC-подписью. Параллельно (если user-agent
не похож на email-preview бот) пишет строку в `link_clicks` для
воронной аналитики sent → clicked → audit_started.

Никакой логики бизнеса здесь нет — это «глупый» редиректор. Webhook
/webhooks/audit-tilda проверяет HMAC в target_url'е независимо.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from loguru import logger
from sqlalchemy.orm import Session

from backend.api.leads import get_db
from backend.db.models import LinkClick, ShortLink
from backend.services.link_shortener import _is_bot_preview


router = APIRouter(tags=["redirects"])


@router.get("/r/{slug}", include_in_schema=False)
async def redirect_short_link(
    slug: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """302 редирект на target_url. Логирует клик (если не бот-превью).

    404 если slug не найден — у нас бессрочные ссылки, так что
    несуществующий slug означает либо опечатку в URL'е, либо перебор.
    """
    link = db.get(ShortLink, slug)
    if link is None:
        raise HTTPException(status_code=404, detail="Ссылка не найдена")

    user_agent = request.headers.get("user-agent", "")
    if not _is_bot_preview(user_agent):
        client_ip = request.client.host if request.client else None
        try:
            db.add(
                LinkClick(
                    slug=slug,
                    inn=link.inn,
                    ip=client_ip,
                    user_agent=user_agent or None,
                )
            )
            db.commit()
        except Exception as exc:  # noqa: BLE001 — клик-лог не валит редирект
            logger.error(
                "link_shortener: не записал клик slug={} inn={}: {!r}",
                slug, link.inn, exc,
            )
            db.rollback()
    else:
        logger.debug(
            "link_shortener: бот-превью отфильтрован slug={} ua={!r}",
            slug, user_agent[:80],
        )

    # 302 (не 301): хотим, чтобы каждый клик прилетал к нам, а не
    # кэшировался в браузере получателя как permanent redirect.
    return RedirectResponse(url=link.target_url, status_code=302)
