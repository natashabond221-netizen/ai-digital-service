"""
IMAP listener — фоновый poller ящика `a.inbox@aidigitalservice.ru`.

Что делает (один тик):

    1. Подключается по IMAP к ящику replies (из settings.imap_user/pass).
    2. SEARCH UNSEEN → список писем, которые мы ещё не обрабатывали.
    3. Для каждого:
       - Парсит From / Reply-To / Subject / тело (text/plain или text/html→plain).
       - Резолвит ИНН: сначала по `In-Reply-To` header (если письмо — ответ
         на нашу рассылку, в `metadata.inn` UniSender кладёт ИНН — но он
         доступен только в bounce-webhook, не в самом письме; так что в
         IMAP-ловце ищем по From-email).
       - Зовёт `process_reply(text, channel="email", provider_message_id=Message-ID,
         email=from_addr, received_at=Date)`.
       - Помечает письмо как прочитанное (\\Seen) после успешной обработки.
       - Если обработка упала — НЕ помечает, при следующем тике попробуем снова.
    4. Логирует статистику.

Запуск:
    python -m backend.agents.replies.imap_listener              # один тик и выход
    python -m backend.agents.replies.imap_listener --watch 60   # каждую минуту (для systemd)

Архитектурные решения:
- НЕ используем IMAP IDLE (push-уведомления) — это сложнее, и для нашего
  объёма (десятки ответов в день) хватит обычного polling раз в N секунд.
- Дедупликация делается в `process_reply` по `(channel, provider_message_id)` —
  если по любой причине письмо обработаем дважды, второй раз просто вернётся
  `duplicate` без побочных эффектов.
- HTML-письма парсим через email.message_from_bytes() + walk(), берём первую
  text/plain часть. Если её нет — html.unescape от text/html (грубо, но для
  классификации тембра ответа этого хватает).
"""
from __future__ import annotations

import asyncio
import email
import email.utils
import html
import imaplib
import re
import sys
from dataclasses import dataclass
from email.header import decode_header
from email.message import Message
from typing import Any

from loguru import logger

from backend.agents.replies.runner import process_reply
from backend.core.settings import settings
from backend.db.session import SessionLocal
from backend.services.prospect_tracking import mark_bounced

# Параметры
DEFAULT_INTERVAL_S = 60
MAX_MESSAGES_PER_TICK = 50  # за один цикл не молотим больше — на случай завала


# ---------------------------------------------------------------- parsing


def _decode_mime_header(raw: str | None) -> str:
    """`=?utf-8?B?...?=` → читабельная строка."""
    if not raw:
        return ""
    parts = decode_header(raw)
    out = []
    for value, charset in parts:
        if isinstance(value, bytes):
            try:
                out.append(value.decode(charset or "utf-8", errors="replace"))
            except (LookupError, TypeError):
                out.append(value.decode("utf-8", errors="replace"))
        else:
            out.append(value)
    return "".join(out).strip()


def _extract_email_addr(raw: str | None) -> str | None:
    """`"Иван Иванов" <ivan@example.com>` → `ivan@example.com`."""
    if not raw:
        return None
    name, addr = email.utils.parseaddr(raw)
    return addr.lower() if addr else None


def _html_to_plain(html_text: str) -> str:
    """Очень грубое HTML → plain. Достаточно для классификатора Replies-агента."""
    # Снести скрипты/стили целиком
    text = re.sub(r"<(script|style).*?</\1>", "", html_text, flags=re.DOTALL | re.IGNORECASE)
    # Перевести <br> и </p> в перенос
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</(p|div|li|h\d)>", "\n", text, flags=re.IGNORECASE)
    # Снести оставшиеся теги
    text = re.sub(r"<[^>]+>", "", text)
    # Декодировать HTML-entities (&nbsp;, &amp; и т.д.)
    text = html.unescape(text)
    # Схлопнуть множественные переносы
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_body(msg: Message) -> str:
    """Достать текст письма. Приоритет text/plain → text/html → пусто."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    for part in msg.walk():
        ctype = part.get_content_type()
        # Не идём в attachments
        disposition = (part.get("Content-Disposition") or "").lower()
        if "attachment" in disposition:
            continue
        if ctype == "text/plain":
            charset = part.get_content_charset() or "utf-8"
            payload = part.get_payload(decode=True) or b""
            try:
                plain_parts.append(payload.decode(charset, errors="replace"))
            except LookupError:
                plain_parts.append(payload.decode("utf-8", errors="replace"))
        elif ctype == "text/html":
            charset = part.get_content_charset() or "utf-8"
            payload = part.get_payload(decode=True) or b""
            try:
                html_parts.append(payload.decode(charset, errors="replace"))
            except LookupError:
                html_parts.append(payload.decode("utf-8", errors="replace"))

    if plain_parts:
        return "\n".join(plain_parts).strip()
    if html_parts:
        return _html_to_plain("\n".join(html_parts))
    return ""


# Отказ доставки: отчёт почтового сервера. Приходит отправителю (m.gorbunov@),
# фильтр его почты пересылает такие письма сюда (решение 05.11).
_BOUNCE_FROM = ("mailer-daemon", "postmaster")
_BOUNCE_SUBJECT = re.compile(
    r"undeliver|delivery status|delivery failure|returned mail|failure notice|"
    r"mail delivery failed|не доставлен|недоставлен|ошибка доставки", re.IGNORECASE)


def _is_bounce(msg: Message) -> bool:
    """True — письмо похоже на отказ доставки, а не на ответ человека."""
    sender = (msg.get("From") or "").lower()
    return (any(m in sender for m in _BOUNCE_FROM)
            or msg.get_content_type() == "multipart/report"
            or bool(_BOUNCE_SUBJECT.search(_decode_mime_header(msg.get("Subject")))))


def _raw_text(msg: Message) -> str:
    """Все текстовые части письма, включая вложения и отчёт о доставке (там адрес получателя)."""
    out: list[str] = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            out.append(payload.decode(part.get_content_charset() or "utf-8", errors="replace"))
        elif isinstance(part.get_payload(), str):
            out.append(part.get_payload())
    return "\n".join(out)


def mark_prospect_bounced(raw: str) -> list[str]:
    """Ставит «не доставлено» разборам, чей адрес есть в отказе. Возвращает названия компаний."""
    with SessionLocal() as db:
        return mark_bounced(db, raw)


def _parsed_date_to_iso(raw_date: str | None) -> str | None:
    if not raw_date:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(raw_date)
    except (TypeError, ValueError):
        return None
    if dt is None:
        return None
    return dt.isoformat()


# ---------------------------------------------------------------- IMAP fetch


@dataclass
class IncomingEmail:
    """Распарсенное входящее письмо — готово к передаче в process_reply."""
    uid: bytes              # IMAP UID, для пометки \Seen после обработки
    message_id: str         # Message-ID header — provider_message_id для дедупа
    from_addr: str | None
    subject: str
    text: str
    received_at_iso: str | None
    bounce_raw: str | None = None  # текст отказа доставки целиком; None — обычное письмо


def _fetch_unseen(mailbox: imaplib.IMAP4_SSL, limit: int) -> list[IncomingEmail]:
    """Достать UNSEEN-письма (не больше limit штук)."""
    typ, data = mailbox.search(None, "UNSEEN")
    if typ != "OK":
        logger.error("IMAP SEARCH UNSEEN failed: {}", data)
        return []

    raw_ids = data[0].split()
    if not raw_ids:
        return []

    # Берём последние `limit` штук (свежие важнее)
    ids_to_fetch = raw_ids[-limit:]
    results: list[IncomingEmail] = []

    for raw_id in ids_to_fetch:
        # BODY.PEEK[] — забрать тело БЕЗ автоматической пометки \Seen.
        # Мы пометим вручную только после успешной обработки.
        typ, msg_data = mailbox.fetch(raw_id, "(BODY.PEEK[])")
        if typ != "OK" or not msg_data or not msg_data[0]:
            logger.warning("IMAP FETCH failed для uid={}: {}", raw_id, msg_data)
            continue

        raw_msg = msg_data[0][1]
        if isinstance(raw_msg, int):
            continue
        msg = email.message_from_bytes(raw_msg)

        # Reply-To приоритетнее From — если клиент явно указал куда писать.
        # Но для outreach обычно его нет — берём From.
        from_addr = _extract_email_addr(msg.get("Reply-To")) or _extract_email_addr(msg.get("From"))
        message_id = (msg.get("Message-ID") or "").strip()
        if not message_id:
            # Без Message-ID нет дедупа — но это редкий случай (все нормальные
            # почтовики его ставят). Используем uid+date как fallback.
            message_id = f"no-message-id:{raw_id.decode()}:{msg.get('Date', '')}"

        results.append(IncomingEmail(
            uid=raw_id,
            message_id=message_id,
            from_addr=from_addr,
            subject=_decode_mime_header(msg.get("Subject")),
            text=_extract_body(msg),
            received_at_iso=_parsed_date_to_iso(msg.get("Date")),
            bounce_raw=_raw_text(msg) if _is_bounce(msg) else None,
        ))

    return results


def _mark_seen(mailbox: imaplib.IMAP4_SSL, uid: bytes) -> None:
    """Пометить письмо как прочитанное (\\Seen)."""
    typ, _ = mailbox.store(uid, "+FLAGS", "\\Seen")
    if typ != "OK":
        logger.warning("IMAP не смог пометить uid={} как Seen", uid)


# ---------------------------------------------------------------- core


@dataclass
class TickStats:
    fetched: int = 0
    processed: int = 0
    skipped_no_body: int = 0
    errors: int = 0


async def tick() -> TickStats:
    """Один проход: подключиться, забрать UNSEEN, прогнать через Replies-агента."""
    stats = TickStats()
    if not settings.has_imap:
        logger.warning("IMAP-доступ не настроен в .env — listener не запустится")
        return stats

    try:
        mbox = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port)
        mbox.login(settings.imap_user, settings.imap_password)
        mbox.select("INBOX")
    except Exception as e:  # noqa: BLE001 — все ошибки login → лог
        logger.exception("IMAP login упал: {}", e)
        stats.errors += 1
        return stats

    try:
        incoming = _fetch_unseen(mbox, MAX_MESSAGES_PER_TICK)
        stats.fetched = len(incoming)
        if stats.fetched:
            logger.info("IMAP: {} новых UNSEEN-писем", stats.fetched)

        for em in incoming:
            if em.bounce_raw is not None:
                try:
                    names = mark_prospect_bounced(em.bounce_raw)
                except Exception:  # noqa: BLE001
                    logger.exception("IMAP: не разобрал отказ uid={}", em.uid)
                    names = []
                if names:
                    # Отказ по письму разбора — не ответ клиента, LLM его не видит.
                    logger.info("IMAP: отказ доставки по разбору: {}", names)
                    stats.processed += 1
                    _mark_seen(mbox, em.uid)
                    continue

            if not em.text:
                logger.info("IMAP: письмо uid={} без текста — пропуск", em.uid)
                stats.skipped_no_body += 1
                _mark_seen(mbox, em.uid)  # пустые письма помечаем — нечего ретраить
                continue

            try:
                # Replies-агент сам найдёт лида по email-адресу (см. _find_lead_by_contact).
                # Если не найдёт — кладёт reply в "безадресный" лог.
                result = await process_reply(
                    text=em.text,
                    channel="email",
                    provider_message_id=em.message_id,
                    received_at=em.received_at_iso,
                    email=em.from_addr,
                )
                logger.info(
                    "IMAP: письмо от {} → стадия {} (class={})",
                    em.from_addr, result.final_stage, result.final_class,
                )
                stats.processed += 1
                # Только при успехе помечаем как прочитанное
                _mark_seen(mbox, em.uid)
            except Exception:  # noqa: BLE001
                logger.exception("IMAP: ошибка обработки uid={}", em.uid)
                stats.errors += 1
                # НЕ помечаем — попробуем ещё раз на следующем тике

    finally:
        try:
            mbox.close()
            mbox.logout()
        except Exception:  # noqa: BLE001 — закрытие best-effort
            pass

    logger.info(
        "IMAP tick: fetched={} processed={} skipped={} errors={}",
        stats.fetched, stats.processed, stats.skipped_no_body, stats.errors,
    )
    return stats


HEARTBEAT_PATH = "/tmp/imap_listener_alive"


async def watch(interval_seconds: int) -> None:
    """Бесконечный цикл — для systemd-сервиса или ручного запуска."""
    logger.info("IMAP listener: watch-режим, тик каждые {} секунд", interval_seconds)
    while True:
        try:
            await tick()
            # Heartbeat для docker healthcheck. Тикнуло — значит, цикл живой
            # и IMAP-сервер доступен (tick() поднимает соединение).
            try:
                with open(HEARTBEAT_PATH, "w") as f:
                    f.write("ok\n")
            except OSError:
                logger.exception("IMAP listener: не удалось обновить heartbeat")
        except Exception:  # noqa: BLE001 — защита от падений в долгом цикле
            logger.exception("IMAP listener: ошибка в tick")
        await asyncio.sleep(interval_seconds)


# ---------------------------------------------------------------- CLI


if __name__ == "__main__":
    """python -m backend.agents.replies.imap_listener            # один тик
    python -m backend.agents.replies.imap_listener --watch 60     # каждую минуту"""
    args = sys.argv[1:]
    if "--watch" in args:
        idx = args.index("--watch")
        interval = int(args[idx + 1]) if idx + 1 < len(args) else DEFAULT_INTERVAL_S
        asyncio.run(watch(interval))
    else:
        stats = asyncio.run(tick())
        print(
            f"fetched={stats.fetched} processed={stats.processed} "
            f"skipped={stats.skipped_no_body} errors={stats.errors}"
        )
