"""Операторские уведомления: email (UniSender) + Telegram. Переиспользуется
приёмом заявок (cold-lead, audit-site) и outreach-heartbeat. Каждый канал
изолирован — падение одного не глушит другой и не валит вызывающий код."""
from __future__ import annotations

import httpx
from loguru import logger

from backend.core.settings import settings
from backend.channels.base import ChannelRecipient
from backend.channels.email_unisender import EmailUnisenderChannel


def telegram_client(timeout: float) -> httpx.AsyncClient:
    """httpx-клиент для Telegram, прибитый к IPv4.

    Прод 03.09.2026: из контейнера api.telegram.org недоступен —
    `[Errno 101] Network is unreachable`, хотя С ХОСТА тот же адрес отдаёт
    302. Причина не в блокировке: у Telegram есть AAAA-запись
    (`2001:67c:4e8:f004::9`), Python предпочитает IPv6, а docker наружу его
    не выпускает. По IPv4 (`149.154.166.110`) всё работает.

    Args:
        timeout: таймаут запроса в секундах.

    Returns:
        Клиент, который резолвит только в IPv4.
    """
    return httpx.AsyncClient(
        timeout=timeout,
        transport=httpx.AsyncHTTPTransport(local_address="0.0.0.0"))


def studio_bot_token() -> str | None:
    """Токен бота, которым пишем КЛИЕНТУ.

    Бот Студии (@Tamstdi_bot) отделён от бота служебных алертов: аудитории
    разные, и клиент не должен получать сообщения из админского бота. Если
    отдельный токен не задан — падаем на алертовый, чтобы доставка works
    как раньше, а не отваливалась молча.

    Returns:
        Токен или None, если не настроен ни один.
    """
    return settings.studio_telegram_bot_token or settings.alerts_telegram_bot_token


async def send_telegram_message(
    chat_id: str | int, message: str,
    *, buttons: list[list[dict]] | None = None,
    token: str | None = None,
    parse_mode: str | None = None,
    topic: str | None = None,
) -> bool:
    """Шлёт сообщение в КОНКРЕТНЫЙ чат. False если не настроен/упал.

    Отдельно от `send_telegram_alert`: тот всегда пишет админу, а клиенту
    нужен его собственный чат. Адресовать по @username нельзя — Telegram
    такого не позволяет, нужен именно `chat_id`, и человек отдаёт его,
    только написав боту первым (см. deep link в `backend/api/telegram.py`).

    Args:
        chat_id: идентификатор чата получателя.
        message: текст сообщения.
        buttons: необязательная клавиатура — список рядов кнопок вида
            `{"text": ..., "url": ...}`.
        token: бот, от имени которого пишем. По умолчанию — бот Студии.
        parse_mode: «HTML» — разметка (блок <pre> копируется касанием); по умолчанию — текст.
        topic: тема группы Михаила (exchange/cold/instagram/assistant), если пишем в рабочий чат;
            в другие чаты игнорируется (спека 2026-11-19-bot-topics).

    Returns:
        True если Telegram принял сообщение.
    """
    bot = token or studio_bot_token()
    if not bot:
        logger.info("Telegram-токен не настроен — сообщение только в лог: {}",
                    message[:80])
        return False
    # base — settings.telegram_base_url: прямой api.telegram.org или
    # Cloudflare-Worker-прокси (на VPS Telegram режется ТСПУ). См. settings.py.
    base = settings.telegram_base_url.rstrip("/")
    url = f"{base}/bot{bot}/sendMessage"
    payload: dict = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": True,
    }
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    if parse_mode:
        payload["parse_mode"] = parse_mode
    if token is None:   # темы — только у бота Студии в рабочем чате Михаила
        from backend.services.tg_topics import thread_for
        thread = await thread_for(chat_id, topic)
        if thread is not None:
            payload["message_thread_id"] = thread
    try:
        async with telegram_client(10.0) as client:
            r = await client.post(url, json=payload)
        if r.status_code != 200:
            logger.warning("Telegram HTTP {}: {}", r.status_code, r.text[:200])
            return False
        return True
    except httpx.HTTPError as e:
        logger.warning("Telegram отправка упала: {}", e)
        return False


async def create_forum_topic(chat_id: str | int, name: str) -> int | None:
    """Новая тема в группе-форуме ботом Студии. Returns: message_thread_id или None (нет прав/тем)."""
    bot = studio_bot_token()
    if not bot:
        return None
    try:
        async with telegram_client(10.0) as client:
            r = await client.post(f"{settings.telegram_base_url.rstrip('/')}/bot{bot}/createForumTopic",
                                  json={"chat_id": chat_id, "name": name})
        body = r.json() if r.content else {}
        if r.status_code != 200 or not body.get("ok"):
            logger.warning("Telegram createForumTopic {}: {}", r.status_code, r.text[:200])
            return None
        return int(body["result"]["message_thread_id"])
    except (httpx.HTTPError, ValueError, KeyError) as e:
        logger.warning("Telegram createForumTopic упал: {}", e)
        return None


async def send_telegram_alert(message: str) -> bool:
    """Один POST к Telegram Bot API. False если не настроен/упал.

    Служебный алерт АДМИНУ: `chat_id` берётся из настроек. Клиенту писать
    этим нельзя — для него `send_telegram_message` с его `chat_id`.
    """
    if not (settings.alerts_telegram_bot_token and settings.alerts_telegram_chat_id):
        logger.info("Telegram-токены не настроены — алерт только в лог: {}", message[:80])
        return False
    return await send_telegram_message(
        settings.alerts_telegram_chat_id, message,
        token=settings.alerts_telegram_bot_token)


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
