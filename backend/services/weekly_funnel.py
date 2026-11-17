"""Недельная воронка ассистента: каждый понедельник в 09:00 МСК, неделя к неделе.

Только цифры из БД, без LLM. Включается тем же флагом, что утренний отчёт
(ASSISTANT_REPORT_ENABLED), и живёт в процессе, взявшем замок `weekly_funnel`.
План: docs/superpowers/plans/2026-11-17-assistant-stage4.md, блок В.

Допущение: «разобрано» и «выбрано» считаются по задачам исполнителя (`assistant_jobs`) —
истории смены статусов карточки в БД нет, разборы руками в Claude Code сюда не попадают.
"""
from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.single_process import lock_for
from backend.db.models import AssistantJob, Prospect, ProspectEvent
from backend.services.morning_report import PANEL_URL, _utc
from backend.services.prospect_tracking import MSK

ROWS = (("found", "Найдено"), ("researched", "Разобрано"), ("chosen", "Выбрано"), ("letters", "Письмо готово"),
        ("sent", "Отправлено"), ("opened", "Открыли ≈"), ("replied", "Ответили"))


def count_week(db: Session, monday: date) -> dict[str, int]:
    """Счётчики воронки за неделю пн–вс по МСК.

    Args:
        db: Сессия БД.
        monday: Понедельник недели.

    Returns:
        found, researched, chosen, letters — штуки; sent, opened, replied — разные компании.
    """
    start = datetime.combine(monday, time(0), tzinfo=MSK)
    end = start + timedelta(days=7)

    def inside(at: datetime | None) -> bool:
        return at is not None and start <= _utc(at) < end

    jobs = db.scalars(select(AssistantJob).where(AssistantJob.kind.in_(("research", "letters")))).all()
    who: dict[str, set] = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)):
        if inside(at):
            who.setdefault(kind, set()).add(pid)
    return {
        "found": sum(1 for at in db.scalars(select(Prospect.created_at)) if inside(at)),
        "researched": sum(1 for j in jobs if j.kind == "research" and j.status == "done" and inside(j.finished_at)),
        "chosen": sum(1 for j in jobs if j.kind == "letters" and inside(j.started_at)),
        "letters": sum(1 for j in jobs if j.kind == "letters" and j.status == "done" and inside(j.finished_at)),
        **{k: len(who.get(k, ())) for k in ("sent", "opened", "replied")},
    }


def build_weekly_report(db: Session, monday: date) -> str:
    """Текст недельной воронки с разницей к прошлой неделе."""
    now, prev = count_week(db, monday), count_week(db, monday - timedelta(days=7))

    def delta(key: str) -> str:
        d = now[key] - prev[key]
        return "=" if d == 0 else f"{d:+d}"

    lines = [f"📊 Неделя {monday:%d.%m}–{monday + timedelta(days=6):%d.%m} (к прошлой):"]
    lines += [f"{title}: {now[key]} ({delta(key)})" for key, title in ROWS]
    lines.append(PANEL_URL)
    return "\n".join(lines)


def seconds_until_monday(now: datetime, *, hour: int) -> float:
    """Секунд до ближайшего понедельника `hour`:00 по МСК (ровно в это время — до следующего)."""
    local = now.astimezone(MSK)
    target = (local - timedelta(days=local.weekday())).replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=7)
    return (target - local).total_seconds()


async def weekly_loop(*, hour: int = 9) -> None:
    """Каждый понедельник в `hour`:00 МСК шлёт воронку прошлой недели. Сбой не роняет цикл."""
    lock = lock_for("weekly_funnel")
    if lock is None:
        return
    logger.info("недельная воронка: цикл в этом процессе")
    from backend.db.session import SessionLocal
    from backend.services.assistant_bot import notify_mikhail

    while True:
        await asyncio.sleep(seconds_until_monday(datetime.now(timezone.utc), hour=hour))
        try:
            today = datetime.now(MSK).date()
            with SessionLocal() as db:
                text = build_weekly_report(db, today - timedelta(days=today.weekday() + 7))
            await notify_mikhail(text)
        except Exception as exc:  # noqa: BLE001 — отчёт не должен ронять цикл
            logger.warning("недельная воронка не ушла: {}", exc)
