"""Дожим — второе письмо тем, кто открыл и молчит, или не открыл (этап 3 ассистента).

Решение Михаила 16.11: «открыл (или перешёл по ссылке) и молчит 3 дня» + «не открыл 5 дней»;
одно второе письмо на компанию; пишет исполнитель по подписке, отправляет Михаил кнопкой в
панели. Только письма почтой: мессенджер Михаил отправляет сам, событий открытия там нет.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import AssistantJob, Prospect, ProspectEvent, ProspectStatus

OPENED_WAIT = timedelta(days=3)
SILENT_WAIT = timedelta(days=5)
ENGAGED = ("opened", "clicked")
STOP = ("replied", "bounced")
REASONS = {"opened": "открыл письмо и молчит", "silent": "не открыл письмо"}


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def candidates(db: Session, now: datetime) -> list[tuple[Prospect, str]]:
    """Кого пора дожать и почему: «opened» или «silent».

    Args:
        db: сессия БД.
        now: текущее время (UTC).
    """
    events: dict = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)):
        events.setdefault(pid, []).append((kind, _utc(at)))
    out = []
    for p in db.scalars(select(Prospect).where(Prospect.status == ProspectStatus.SENT)):
        sent = (p.letters or {}).get("sent") or {}
        if not sent.get("at") or sent.get("channel") or (p.letters or {}).get("followup") or not p.email:
            continue
        ev = events.get(p.id, [])
        if any(k in STOP for k, _ in ev):
            continue
        engaged = sorted(at for k, at in ev if k in ENGAGED)
        sent_at = _utc(datetime.fromisoformat(sent["at"]))
        if engaged and now - engaged[0] >= OPENED_WAIT:
            out.append((p, "opened"))
        elif not engaged and now - sent_at >= SILENT_WAIT:
            out.append((p, "silent"))
    return out


def queue_followups(db: Session, now: datetime) -> list[str]:
    """Помечает кандидатов и ставит исполнителю задачи «дожим». Возвращает имена."""
    names = []
    for p, reason in candidates(db, now):
        p.letters = {**(p.letters or {}), "followup": {"reason": reason, "requested_at": now.isoformat()}}
        db.add(AssistantJob(kind="followup", status="queued", prospect_id=p.id, args={"reason": reason},
                            started_at=now))
        names.append(p.name)
    db.commit()
    if names:
        logger.info("дожим: поставлено {} — {}", len(names), ", ".join(names))
    return names
