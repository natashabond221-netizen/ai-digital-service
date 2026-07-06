"""Операторские уведомления: email (UniSender) + Telegram. Переиспользуется
приёмом заявок (cold-lead, audit-site) и outreach-heartbeat. Каждый канал
изолирован — падение одного не глушит другой и не валит вызывающий код."""
from __future__ import annotations

import httpx
from loguru import logger

from backend.core.settings import settings
from backend.channels.base import ChannelRecipient
from backend.channels.email_unisender import EmailUnisenderChannel


async def send_telegram_alert(message: str) -> bool:
    """Один POST к Telegram Bot API. False если не настроен/упал."""
    if not (settings.alerts_telegram_bot_token and settings.alerts_telegram_chat_id):
        logger.info("Telegram-токены не настроены — алерт только в лог: {}", message[:80])
        return False
    # base — settings.telegram_base_url: прямой api.telegram.org или
    # Cloudflare-Worker-прокси (на VPS Telegram режется ТСПУ). См. settings.py.
    base = settings.telegram_base_url.rstrip("/")
    url = f"{base}/bot{settings.alerts_telegram_bot_token}/sendMessage"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json={
                "chat_id": settings.alerts_telegram_chat_id,
                "text": message,
                "disable_web_page_preview": True,
            })
        if r.status_code != 200:
            logger.warning("Telegram HTTP {}: {}", r.status_code, r.text[:200])
            return False
        return True
    except httpx.HTTPError as e:
        logger.warning("Telegram отправка упала: {}", e)
        return False


async def notify_operator(subject: str, body: str) -> None:
    """Уведомление оператору о новой заявке — email + Telegram. Оба канала
    независимы (свой try/except), любая ошибка гасится: приём заявки не валим."""
    text = f"{subject}\n\n{body}"
    try:
        await send_telegram_alert(text)
    except Exception as exc:  # noqa: BLE001
        logger.warning("notify_operator telegram упал: {}", exc)
    try:
        channel = EmailUnisenderChannel()
        recipient = ChannelRecipient(inn="", name="Оператор", email=settings.cold_lead_notify_email)
        await channel.send(recipient, subject, body)
    except Exception as exc:  # noqa: BLE001
        logger.warning("notify_operator email упал: {}", exc)
