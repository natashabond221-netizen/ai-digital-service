"""
Idempotent send helper для ad-hoc outreach-скриптов.

После triple-send-инцидента с pilot АСОИК (2026-05-20, 3 копии письма
ушли за 10 секунд из-за SQL-ошибки в SSH retry-loop) все ad-hoc
send-скрипты ОБЯЗАНЫ ходить через safe_send_email — он гарантирует,
что повторный запуск с тем же tx_id не вызовет UniSender API повторно.

Архитектура (см. docs/superpowers/specs/2026-05-20-idempotent-send-pattern-design.md):
- Запись OutreachAttempt со status='pending' создаётся ДО вызова API.
- IntegrityError по unique(tx_id) → читаем существующую запись.
- Если статус 'sent'/'permanent_failure' → возвращаем без API-вызова.
- Если 'pending' старше 60 секунд → считаем предыдущую попытку
  оборванной, переводим в 'failed' и продолжаем как новая попытка.

Вне scope:
- backend.agents.briefer.runner._send_briefer_email не использует этот
  helper — Briefer вызывается из webhook-обработчика без shell-обёртки,
  retry-loop там невозможен.
- Outreach-узел графа (outreach_channel='manual' сейчас) — при
  активации будет интегрирован отдельно.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.channels.base import ChannelRecipient, SendStatus
from backend.channels.email_unisender import EmailUnisenderChannel
from backend.db.models import OutreachAttempt

# Максимальный возраст 'pending' записи, после которого считаем
# предыдущую попытку оборванной. 60s покрывает реальный HTTP-таймаут
# UniSender (15s) + запас на сетевые ретраи.
PENDING_TIMEOUT_SECONDS = 60


def safe_send_email(
    *,
    db: Session,
    lead_inn: str,
    tx_id: str,
    subject: str,
    body: str,
    recipient_email: str,
    recipient_name: str,
    fio_director: str | None,
    template_version: str,
    is_reengagement: bool = False,
) -> OutreachAttempt:
    """Идемпотентная отправка одного письма через UniSender Go.

    Args:
        db: открытая sync-сессия SQLAlchemy. Caller commit'ает свои
            изменения (например, обновление leads.stage), функция
            commit'ает только свои строки в outreach_attempts.
        lead_inn: ИНН лида (для FK + tx_id).
        tx_id: уникальный ключ. Рекомендуемый формат
            `f"{lead_inn}:{template_version}:{batch_id}"`.
        subject: тема письма.
        body: текст письма (plain).
        recipient_email: куда слать.
        recipient_name: имя/название компании для логов.
        fio_director: ФИО директора (для блока «Кому» в письме).
        template_version: версия Pain-Mapper/шаблона (для аналитики).
        is_reengagement: True для дожимающего письма (Sprint 12). Помечает
            запись в outreach_attempts для аналитики. Идемпотентность всё
            равно через tx_id — этот флаг только для отчётности.

    Returns:
        OutreachAttempt — финальное состояние записи в БД. Caller
        смотрит на attempt.status (sent/failed/permanent_failure)
        и attempt.provider_job_id.

    Raises:
        Не raise'ит при бизнес-ошибках канала — все они в
        OutreachAttempt.status. Программные ошибки (БД unreachable
        и т.п.) пробрасываются как есть.
    """
    # 1. Pre-flight: пытаемся вставить pending-запись. Если tx_id уже
    #    существует — IntegrityError, читаем существующую.
    new_attempt = OutreachAttempt(
        lead_inn=lead_inn,
        tx_id=tx_id,
        channel="email_unisender",
        template_version=template_version,
        status="pending",
        recipient_email=recipient_email,
        subject=subject,
        is_reengagement=is_reengagement,
    )
    try:
        db.add(new_attempt)
        db.commit()
        db.refresh(new_attempt)
        attempt = new_attempt
        logger.info(f"safe_send_email: создана pending tx_id={tx_id}")
    except IntegrityError:
        db.rollback()
        attempt = db.scalar(
            select(OutreachAttempt).where(OutreachAttempt.tx_id == tx_id)
        )
        if attempt is None:
            # Невероятно (IntegrityError был на unique, но SELECT не нашёл
            # запись) — пробрасываем как программную ошибку.
            raise RuntimeError(
                f"safe_send_email: IntegrityError на tx_id={tx_id}, но SELECT не нашёл запись"
            )

        if attempt.status == "sent":
            logger.info(
                f"safe_send_email: tx_id={tx_id} уже отправлен "
                f"(job_id={attempt.provider_job_id}), пропускаем"
            )
            return attempt
        if attempt.status == "permanent_failure":
            logger.warning(
                f"safe_send_email: tx_id={tx_id} permanent_failure "
                f"({attempt.error}), пропускаем"
            )
            return attempt
        if attempt.status == "pending":
            age_s = (
                datetime.now(timezone.utc) - attempt.created_at
            ).total_seconds()
            if age_s < PENDING_TIMEOUT_SECONDS:
                logger.warning(
                    f"safe_send_email: tx_id={tx_id} in flight "
                    f"(age={age_s:.1f}s), пропускаем"
                )
                return attempt
            # Старше 60s — переводим в failed и продолжаем как новая попытка.
            logger.warning(
                f"safe_send_email: tx_id={tx_id} pending слишком долго "
                f"(age={age_s:.1f}s), помечаем failed и пробуем заново"
            )
            attempt.status = "failed"
            attempt.error = "previous_attempt_timeout"
            db.commit()
        # status == 'failed' — продолжаем как новая попытка, переводим в pending.
        attempt.status = "pending"
        attempt.error = None
        db.commit()
        db.refresh(attempt)

    # 2. Вызов UniSender API
    channel = EmailUnisenderChannel()
    recipient = ChannelRecipient(
        inn=lead_inn,
        name=recipient_name,
        email=recipient_email,
        fio_director=fio_director,
    )

    async def _do_send() -> Any:
        return await channel.send(recipient, subject, body)

    result = asyncio.run(_do_send())

    # 3. Фиксируем результат
    if result.status == SendStatus.SENT:
        attempt.status = "sent"
        attempt.provider_job_id = result.provider_message_id
        attempt.sent_at = datetime.now(timezone.utc)
    elif result.status == SendStatus.PERMANENT_FAILURE:
        attempt.status = "permanent_failure"
        attempt.error = result.error
    else:  # SendStatus.RETRY
        attempt.status = "failed"
        attempt.error = result.error

    db.commit()
    db.refresh(attempt)
    logger.info(
        f"safe_send_email: tx_id={tx_id} → status={attempt.status} "
        f"job_id={attempt.provider_job_id} error={attempt.error}"
    )
    return attempt
