"""Утренний отчёт ассистента: вчерашняя воронка разборов и что ждёт Михаила.

Шлётся в 08:00 МСК (решение Михаила 13.11) служебным ботом алертов. Только цифры из
БД, без LLM. Биржи сюда не входят: их пока ведёт отдельный бот FL Hot Lead на VPS
(перенос — этап 3 спеки 2026-11-13-assistant-design.md).
"""
from __future__ import annotations

import asyncio
import fcntl
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import IO

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.db.models import AssistantJob, Prospect, ProspectEvent, ProspectStatus
from backend.services.prospect_tracking import MSK

PANEL_URL = "https://app.aidigitalservice.ru/"
LOCK_FILE = Path("/tmp/assistant_morning_report.lock")


def _utc(at: datetime) -> datetime:
    """SQLite отдаёт время без зоны; храним всегда UTC."""
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def build_morning_report(db: Session, day: date) -> str:
    """Текст отчёта за сутки `day` по Москве плюс то, что ждёт Михаила сейчас.

    Args:
        db: Сессия БД.
        day: Отчётные сутки (обычно вчера по МСК).

    Returns:
        Текст для Telegram.
    """
    start = datetime.combine(day, time(0), tzinfo=MSK)
    end = start + timedelta(days=1)

    def in_day(at: datetime | None) -> bool:
        return at is not None and start <= _utc(at) < end

    found = sum(1 for at in db.scalars(select(Prospect.created_at)) if in_day(at))
    jobs = [j for j in db.scalars(select(AssistantJob)).all() if in_day(j.finished_at)]
    researched = sum(1 for j in jobs if j.kind == "research" and j.status == "done")
    letters = sum(1 for j in jobs if j.kind == "letters" and j.status == "done")
    failed = sum(1 for j in jobs if j.status == "failed")
    cost = sum(j.cost_usd or 0 for j in jobs)

    who: dict[str, set] = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)):
        if in_day(at):
            who.setdefault(kind, set()).add(pid)

    def n(kind: str) -> int:
        return len(who.get(kind, ()))

    def count(status: ProspectStatus, *extra) -> int:
        return db.scalar(select(func.count()).select_from(Prospect)
                         .where(Prospect.status == status, *extra)) or 0

    lines = [
        f"☀️ Утро. Вчера, {day:%d.%m}:",
        f"Найдено: {found} · Разобрано исполнителем: {researched} · Писем написано: {letters}",
        f"Отправлено: {n('sent')} · Открыли ≈: {n('opened')} · Перешли: {n('clicked')} · "
        f"Ответили: {n('replied')}" + (f" · Не доставлено: {n('bounced')}" if n("bounced") else ""),
    ]
    if failed:
        lines.append(f"Не справился исполнитель: {failed}")
    if cost:
        lines.append(f"Расход исполнителя по ценам API (оценка, платит подписка): ${cost:.2f}")
    lines += [
        "",
        "Ждут вас:",
        f"Выбрать зацепки: {count(ProspectStatus.RESEARCHED)} · "
        f"Отправить письмо: {count(ProspectStatus.DRAFTED)}",
        f"В очереди с сайтом: {count(ProspectStatus.QUEUED, Prospect.website.is_not(None))}",
        PANEL_URL,
    ]
    return "\n".join(lines)


def seconds_until(now: datetime, *, hour: int) -> float:
    """Секунд до ближайших `hour`:00 по Москве (ровно в это время — до следующих суток).

    Args:
        now: Текущее время с зоной.
        hour: Час по МСК.
    """
    local = now.astimezone(MSK)
    target = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if target <= local:
        target += timedelta(days=1)
    return (target - local).total_seconds()


def acquire_single_lock(path: Path) -> IO | None:
    """Замок «отчёт шлёт один процесс»: у бэкенда 4 процесса uvicorn в одном контейнере.

    Замок держится, пока открыт файл (до конца процесса); умер процесс — замок свободен.

    Returns:
        Открытый файл замка или None, если его уже держит другой процесс.
    """
    f = open(path, "a")  # noqa: SIM115 — держим открытым всю жизнь процесса
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


async def report_loop(*, hour: int = 8) -> None:
    """Каждый день в `hour`:00 МСК шлёт отчёт за вчера. Сбой одного дня цикл не роняет.

    Цикл живёт только в процессе, взявшем замок; остальные выходят сразу.
    """
    lock = acquire_single_lock(LOCK_FILE)
    if lock is None:
        return
    logger.info("утренний отчёт: цикл в этом процессе")
    from backend.db.session import SessionLocal
    from backend.services.notify import send_telegram_alert

    while True:
        await asyncio.sleep(seconds_until(datetime.now(timezone.utc), hour=hour))
        try:
            yesterday = datetime.now(MSK).date() - timedelta(days=1)
            with SessionLocal() as db:
                text = build_morning_report(db, yesterday)
            await send_telegram_alert(text)
        except Exception as exc:  # noqa: BLE001 — отчёт не должен ронять цикл
            logger.warning("утренний отчёт не ушёл: {}", exc)
