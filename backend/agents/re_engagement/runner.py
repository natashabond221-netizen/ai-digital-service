"""Re-engagement cron-agent — Sprint 12.

Раз в час: SELECT кандидатов в окне 48-72ч → render_followup →
safe_send_email → пометка enrichment.reengagement_log.

Запуск:
    python -m backend.agents.re_engagement.runner             # один тик
    python -m backend.agents.re_engagement.runner --dry-run   # без отправки

См. docs/superpowers/specs/2026-05-25-re-engagement-agent-design.md.
"""
from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, List, Literal

from loguru import logger
from sqlalchemy import func, not_, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from backend.agents.re_engagement.templates import REENGAGEMENT_VERSION, render_followup
from backend.core.settings import settings
from backend.db.models import EmailEvent, Lead, LeadStage, OutreachAttempt
from backend.db.session import SessionLocal
from backend.services.outreach_sender import safe_send_email

# Допустимые значения trigger_event, которые мы кладём в
# enrichment.reengagement_log.trigger_event для последующей аналитики.
TriggerEvent = Literal["opened", "clicked", "no_event"]


def _classify_trigger(events: Iterable[dict]) -> TriggerEvent:
    """Возвращает trigger_event для записи в reengagement_log.

    ЭТА ФУНКЦИЯ НЕ ВЛИЯЕТ НА РЕШЕНИЕ "ДОЖИМАТЬ ИЛИ НЕТ" — это решает
    SQL-фильтр в _select_candidates. _classify_trigger используется
    только для телеметрии.

    Приоритет: clicked > opened > no_event. delivered/bounced/etc игнорим.
    """
    seen_opened = False
    for ev in events:
        if ev.get("event_type") == "clicked":
            return "clicked"
        if ev.get("event_type") == "opened":
            seen_opened = True
    return "opened" if seen_opened else "no_event"


# Стадии, кандидаты которых мы дожимаем. Вариант B из спеки —
# OPENED/CLICKED в enum НЕ добавляем (технические события живут в
# email_events). Здесь только SENT и MEETING_REQUESTED (Sprint 9 backlog
# риск 1 — клиент попросил встречу и пропал).
_REENGAGE_STAGES = (LeadStage.SENT, LeadStage.MEETING_REQUESTED)

# События, наличие которых отсекает лида от дожима (мёртвый адрес).
_DEAD_EVENTS = ("hard_bounced", "spam_complaint", "unsubscribed")


def _select_candidates(
    db: Session,
    *,
    now: datetime,
    limit: int,
) -> List[Lead]:
    """SELECT лидов для дожима в окне 48-72ч.

    Окно `last_sent_at BETWEEN now-72h AND now-48h`:
      - cron бежит раз в час → лид с sent_at=50h попадёт через час после
        нижней границы;
      - верхняя граница не даёт «оживить» лида с sent_at=30 дней назад
        (если cron долго не работал), что выглядело бы как спам.

    Дополнительные фильтры:
      - stage IN (sent, meeting_requested) — вариант B из спеки;
      - email IS NOT NULL — слать нечего без адреса;
      - НЕ дожимали раньше (enrichment.reengagement_log отсутствует);
      - НЕТ ни одного hard_bounced/spam_complaint/unsubscribed события.

    ORDER BY last_sent_at ASC — FIFO в окне (старые в окне идут первыми).

    Args:
        db: открытая SQLAlchemy-сессия (sync).
        now: текущий момент в UTC (передаётся явно для тестируемости).
        limit: верхняя граница числа кандидатов в одном тике.

    Returns:
        Список Lead, отсортированных по last_sent_at ASC.
    """
    upper = now - timedelta(hours=48)
    lower = now - timedelta(hours=72)

    # Подзапрос: последняя `sent`-попытка для каждого лида (НЕ reengagement),
    # её sent_at должна попасть в окно.
    last_sent_subq = (
        select(
            OutreachAttempt.lead_inn,
            func.max(OutreachAttempt.sent_at).label("last_sent_at"),
        )
        .where(
            OutreachAttempt.status == "sent",
            OutreachAttempt.is_reengagement.is_(False),
        )
        .group_by(OutreachAttempt.lead_inn)
        .subquery()
    )

    # EXISTS для «есть хотя бы одно мёртвое событие» — каноничнее, чем
    # LEFT JOIN + IS NULL, и явно выражает суть фильтра.
    dead_event_exists = (
        select(EmailEvent.event_id)
        .where(
            EmailEvent.inn == Lead.inn,
            EmailEvent.event_type.in_(_DEAD_EVENTS),
        )
        .exists()
    )

    # Проверка "enrichment не содержит ключ reengagement_log" работает
    # по-разному в Postgres (оператор `?`) и SQLite (json_extract). На
    # уровне SQLAlchemy получаем диалект из bind движка сессии.
    # SA 2.x: get_bind() — поддерживаемый API. Если bind отсутствует
    # (некорректно собранная Session), get_bind() кинет UnboundExecutionError —
    # это лучше, чем тихий fallback в SQLite-ветку на проде.
    dialect_name = db.get_bind().dialect.name
    if dialect_name == "postgresql":
        # JSONB-оператор `?` через has_key
        no_reengagement = not_(Lead.enrichment.has_key("reengagement_log"))  # noqa: W601
    else:
        # SQLite (тесты): JSON-функция json_extract возвращает NULL
        # если ключа нет.
        no_reengagement = func.json_extract(
            Lead.enrichment, "$.reengagement_log"
        ).is_(None)

    stmt = (
        select(Lead)
        .join(last_sent_subq, last_sent_subq.c.lead_inn == Lead.inn)
        .where(
            Lead.stage.in_(_REENGAGE_STAGES),
            Lead.email.is_not(None),
            last_sent_subq.c.last_sent_at >= lower,
            last_sent_subq.c.last_sent_at <= upper,
            no_reengagement,
            not_(dead_event_exists),
        )
        .order_by(last_sent_subq.c.last_sent_at.asc())
        .limit(limit)
    )
    return list(db.scalars(stmt).all())


HEARTBEAT_PATH = "/tmp/reengage_alive"


def _events_for(db: Session, inn: str) -> list[dict]:
    """Все события для лида в формате [{event_type, event_at}, ...]."""
    rows = db.scalars(
        select(EmailEvent).where(EmailEvent.inn == inn)
    ).all()
    return [{"event_type": r.event_type, "event_at": r.event_at} for r in rows]


def _last_sent_subject(db: Session, inn: str) -> str:
    """Subject последнего успешного `sent`-attempt'а (не reengagement)."""
    row = db.scalar(
        select(OutreachAttempt)
        .where(
            OutreachAttempt.lead_inn == inn,
            OutreachAttempt.status == "sent",
            OutreachAttempt.is_reengagement.is_(False),
        )
        .order_by(OutreachAttempt.sent_at.desc())
        .limit(1)
    )
    return (row.subject if row and row.subject else "") or ""


def run_once(*, dry_run: bool = False) -> dict:
    """Один тик cron'а. Возвращает счётчики для лога/тестов."""
    if not settings.reengagement_enabled and not dry_run:
        logger.info("reengage: REENGAGEMENT_ENABLED=false → выход без действий")
        return {"enabled": False, "sent": 0, "skipped": 0}

    now = datetime.now(timezone.utc)

    with SessionLocal() as db:
        candidates = _select_candidates(
            db, now=now, limit=settings.reengagement_hourly_limit
        )
        logger.info("reengage: запуск (dry_run={}), кандидатов={}", dry_run, len(candidates))

        sent_count = 0
        skipped_count = 0

        for lead in candidates:
            trigger = _classify_trigger(_events_for(db, lead.inn))
            subject, body = render_followup(lead, _last_sent_subject(db, lead.inn))

            if dry_run:
                logger.info(
                    "reengage[dry]: lead={} trigger={} subject={!r}",
                    lead.inn, trigger, subject,
                )
                skipped_count += 1
                continue

            tx_id = f"{lead.inn}:{REENGAGEMENT_VERSION}:reengage"
            result = safe_send_email(
                db=db,
                lead_inn=lead.inn,
                tx_id=tx_id,
                subject=subject,
                body=body,
                recipient_email=lead.email,
                recipient_name=lead.name,
                fio_director=lead.fio_director,
                template_version=REENGAGEMENT_VERSION,
                is_reengagement=True,
            )

            if result.status != "sent":
                logger.warning(
                    "reengage: lead={} → пропуск, status={} err={!r}",
                    lead.inn, result.status, result.error,
                )
                skipped_count += 1
                continue

            # Помечаем enrichment.reengagement_log — главный источник
            # идемпотентности (помимо tx_id в outreach_attempts).
            log_entry = {
                "sent_at": now.isoformat(),
                "version": REENGAGEMENT_VERSION,
                "provider_message_id": result.provider_job_id,
                "trigger_event": trigger,
            }
            # SQLAlchemy не видит мутации dict без flag_modified
            lead.enrichment = dict(lead.enrichment or {})
            lead.enrichment["reengagement_log"] = log_entry
            flag_modified(lead, "enrichment")
            db.commit()

            sent_count += 1
            logger.info(
                "reengage: lead={} trigger={} → отправлено job_id={}",
                lead.inn, trigger, result.provider_job_id,
            )

    # Heartbeat
    try:
        Path(HEARTBEAT_PATH).touch()
    except OSError as exc:
        logger.warning("reengage: heartbeat write failed: {!r}", exc)

    logger.info("reengage: завершён sent={} skipped={}", sent_count, skipped_count)
    return {"enabled": True, "sent": sent_count, "skipped": skipped_count}


def _main() -> int:
    parser = argparse.ArgumentParser(description="Re-engagement Agent — Sprint 12")
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Печатает кандидатов и subject без отправки. Игнорирует REENGAGEMENT_ENABLED.",
    )
    args = parser.parse_args()
    run_once(dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
