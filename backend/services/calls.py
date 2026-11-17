"""Звонки Михаила (этап 4, блок Г): кому позвонить утром, короткий скрипт, итог → карточка,
напоминание.

Звонит только Михаил: голосовой обзвонщик запрещён ст. 44.1-1 ФЗ «О связи». Итог звонка —
событие `prospect_events` kind=`call`, detail `{outcome, remind_at, reminded_at}`; отдельной
таблицы нет. Скрипт собирает код из разбора — без модели и без денег.
План: docs/superpowers/plans/2026-11-17-assistant-stage4.md.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from backend.core.single_process import lock_for
from backend.db.models import Prospect, ProspectEvent, ProspectStatus
from backend.services.morning_report import _utc
from backend.services.prospect_tracking import MSK

LIMIT = 5
SILENT_DAYS = 3        # письмо открыли и молчат столько дней — пора звонить
CALL_PAUSE_DAYS = 7    # после звонка неделю не предлагаем снова
DEFAULT_HOUR = 10      # «напомни в четверг» без часа
WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
NO_MAIL_STATUSES = (ProspectStatus.RESEARCHED, ProspectStatus.CHOSEN, ProspectStatus.DRAFTED)


class CallError(Exception):
    """Итог звонка не записан: карточка не найдена или названию подходят несколько."""


def pick_calls(db: Session, now: datetime, limit: int = LIMIT) -> list[dict[str, Any]]:
    """Кому позвонить сегодня: сначала «открыл и молчит», потом карточки без почты.

    Args:
        db: Сессия БД.
        now: Текущее время с зоной.
        limit: Сколько карточек в списке.

    Returns:
        [{id, name, city, phone, reason, script}] по порядку звонка.
    """
    events: dict[Any, dict[str, list[datetime]]] = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)):
        events.setdefault(pid, {}).setdefault(kind, []).append(_utc(at))
    warm, cold = [], []
    for p in db.scalars(select(Prospect).where(Prospect.phone.is_not(None)).order_by(Prospect.updated_at.desc())):
        ev = events.get(p.id, {})
        if any(at > now - timedelta(days=CALL_PAUSE_DAYS) for at in ev.get("call", [])):
            continue
        if "replied" in ev or "bounced" in ev:
            continue
        if ev.get("opened") and ev.get("sent") and min(ev["sent"]) <= now - timedelta(days=SILENT_DAYS):
            warm.append((p, f"открыл письмо {min(ev['opened']).astimezone(MSK):%d.%m}, молчит"))
        elif not p.email and p.status in NO_MAIL_STATUSES:
            cold.append((p, "нет почты"))
    return [{"id": str(p.id), "name": p.name, "city": p.city, "phone": p.phone, "reason": reason,
             "script": script(p, warm=reason != "нет почты")} for p, reason in (warm + cold)[:limit]]


def script(p: Prospect, *, warm: bool) -> str:
    """Скрипт звонка в 3–4 строки по выбранной (или первой) зацепке и заходу разбора.

    Вопрос — о его бизнесе, не о недосмотре (урок «наезда», writing.md).
    """
    rz, choice = p.razbor or {}, p.choice or {}
    hooks = [h for h in rz.get("hooks") or [] if isinstance(h, dict)]
    picked = [h for i, h in enumerate(hooks) if (h.get("n") or i + 1) in (choice.get("hooks") or [])]
    hook = (picked or hooks or [None])[0]
    code = choice.get("approach") or rz.get("recommended")
    first = next((a.get("first_line") for a in rz.get("approaches") or [] if a.get("code") == code), None)
    lines = ["«Здравствуйте, это Михаил, студия AI Digital Service."
             + (" Отправлял вам письмо — удобно пару минут?»" if warm else " Удобно пару минут?»")]
    if first:
        lines.append(f"Заход: {first}")
    if hook:
        lines.append(f"Зацепка: {hook.get('title', '')}" + (f" — {hook['benefit']}" if hook.get("benefit") else ""))
    lines.append("Вопрос: «Откуда к вам сейчас чаще приходят клиенты — звонок, сайт, мессенджеры?» "
                 "Цель: показать демо или взять почту того, кто решает.")
    return "\n".join(lines)


def _norm(s: str) -> str:
    return re.sub(r"[^\wё]+", " ", s.lower().replace("ё", "е")).strip()


def _find(db: Session, company: str) -> Prospect:
    q = _norm(company)
    if not q:
        raise CallError("не нашёл карточку: не назвали компанию")
    all_p = db.scalars(select(Prospect)).all()
    exact = [p for p in all_p if _norm(p.name) == q]
    hits = exact or [p for p in all_p if q in _norm(p.name) or _norm(p.name) in q]
    if not hits:
        raise CallError(f"не нашёл карточку «{company}» — назовите, как в панели")
    if len(hits) > 1:
        raise CallError("подходят несколько: " + ", ".join(sorted(p.name for p in hits)[:5]) + " — уточните")
    return hits[0]


def _remind_at(raw: str | None, now: datetime) -> datetime | None:
    """«2026-11-20T11:00» или «2026-11-20» по МСК → время; прошлое и мусор → None."""
    if not raw:
        return None
    try:
        at = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if len(raw) <= 10:
        at = datetime.combine(at.date(), time(DEFAULT_HOUR))
    at = at if at.tzinfo else at.replace(tzinfo=MSK)
    return at if at > now else None


def fmt_when(at: datetime) -> str:
    """«чт 20.11 11:00» по МСК."""
    local = at.astimezone(MSK)
    return f"{WEEKDAYS[local.weekday()]} {local:%d.%m %H:%M}"


def log_call(db: Session, company: str, outcome: str, remind_at: str | None, now: datetime) -> dict[str, Any]:
    """Записывает итог звонка в карточку.

    Args:
        db: Сессия БД.
        company: Название, как сказал Михаил.
        outcome: Итог своими словами.
        remind_at: Когда напомнить, ISO по МСК (или None).
        now: Текущее время с зоной.

    Returns:
        {prospect_id, name, remind_text} — remind_text None, если напоминания нет.

    Raises:
        CallError: карточка не найдена или подходят несколько.
    """
    p = _find(db, company)
    when = _remind_at(remind_at, now)
    db.add(ProspectEvent(prospect_id=p.id, kind="call", at=now,
                         detail={"outcome": outcome, "remind_at": when.isoformat() if when else None}))
    db.commit()
    logger.info("звонок: {} — {} (напомнить {})", p.name, outcome, when)
    return {"prospect_id": str(p.id), "name": p.name, "remind_text": fmt_when(when) if when else None}


async def send_due_reminders(factory: sessionmaker, now: datetime,
                             notify: Callable[[str], Awaitable[Any]]) -> int:
    """Шлёт наступившие напоминания о звонках, каждое один раз.

    Returns:
        Сколько отправлено.
    """
    sent = 0
    with factory() as db:
        rows = db.execute(select(ProspectEvent, Prospect).join(Prospect, Prospect.id == ProspectEvent.prospect_id)
                          .where(ProspectEvent.kind == "call")).all()
        for ev, p in rows:
            d = ev.detail or {}
            if not d.get("remind_at") or d.get("reminded_at") or datetime.fromisoformat(d["remind_at"]) > now:
                continue
            await notify(f"📞 Напоминание: позвонить «{p.name}» {p.phone or '(телефона нет)'}\n"
                         f"Прошлый итог: {d.get('outcome') or '—'}")
            ev.detail = {**d, "reminded_at": now.isoformat()}
            flag_modified(ev, "detail")
            db.commit()
            sent += 1
    return sent


def calls_message(items: list[dict[str, Any]]) -> str | None:
    """Утреннее сообщение «кому позвонить»; пустой список — None (не шлём)."""
    if not items:
        return None
    parts = ["📞 Кому позвонить сегодня:"]
    for n, it in enumerate(items, 1):
        parts.append(f"\n{n}. {it['name']} ({it.get('city') or '—'}) {it['phone']} — {it['reason']}\n{it['script']}")
    parts.append("\nПосле звонка скажите итог: «итог звонка <компания>: … , напомни в четверг в 11».")
    return "\n".join(parts)


async def reminders_loop(every_s: int = 600) -> None:
    """Раз в 10 минут шлёт наступившие напоминания. Живёт в процессе с замком `call_reminders`."""
    lock = lock_for("call_reminders")
    if lock is None:
        return
    from backend.db.session import SessionLocal
    from backend.services.assistant_bot import notify_mikhail
    while True:
        try:
            await send_due_reminders(SessionLocal, datetime.now(timezone.utc), notify_mikhail)
        except Exception as exc:  # noqa: BLE001 — напоминания не должны ронять цикл
            logger.warning("напоминания о звонках: {}", exc)
        await asyncio.sleep(every_s)
