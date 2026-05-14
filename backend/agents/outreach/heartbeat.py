"""
Heartbeat-монитор канала outreach.

Что делает:
  1. Раз в N минут смотрит на состояние воронки:
     - max(last_outreach_at) — последняя успешная отправка по системе.
     - count(stage='pitched' AND human_edited_at < now-1h) — очередь, которая
       уже одобрена менеджером и должна была уйти.
  2. Если max(last_outreach_at) > 3h И очередь не пустая → ALERT в Telegram.
  3. Дедуп алертов: если за последние 30 минут уже алертили — молчим. Иначе
     при 5-минутных тиках получим спам.

Запуск:
  python -m backend.agents.outreach.heartbeat              # один тик и выход
  python -m backend.agents.outreach.heartbeat --watch 300  # каждые 5 минут (для systemd / cron)

Алерт идёт в `settings.alerts_telegram_chat_id` через `alerts_telegram_bot_token`.
Намеренно отдельный канал от outreach: если падает outreach — алерт всё равно
дойдёт. Если оба токена не заданы — heartbeat работает (логирует), просто
без алертов.
"""
from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from loguru import logger
from sqlalchemy import func, select, text

from backend.core.settings import settings
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal

# Пороги — оставлены константами, тюнить только при изменении профиля.
SILENT_THRESHOLD = timedelta(hours=3)        # сколько канал может молчать без алерта
PITCHED_GRACE = timedelta(hours=1)           # время «отлежки» после edit
ALERT_COOLDOWN = timedelta(minutes=30)       # минимальный интервал между алертами

# Файл-маркер последнего алерта (чтобы не спамить при 5-минутных тиках).
# Кладём в проект, не в /tmp — переживает рестарт машины.
_STATE_FILE = Path(".heartbeat_last_alert")


@dataclass
class HeartbeatStatus:
    last_outreach_at: datetime | None
    silent_for: timedelta | None  # None если ни одной отправки никогда не было
    pitched_overdue: int          # сколько лидов в PITCHED ждут больше PITCHED_GRACE
    failed_permanently: int       # счётчик outreach_failed_permanently=true
    should_alert: bool
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "last_outreach_at": self.last_outreach_at.isoformat() if self.last_outreach_at else None,
            "silent_for_seconds": int(self.silent_for.total_seconds()) if self.silent_for else None,
            "pitched_overdue": self.pitched_overdue,
            "failed_permanently": self.failed_permanently,
            "should_alert": self.should_alert,
            "reason": self.reason,
        }


# ---------------------------------------------------------------- core


def _check_status() -> HeartbeatStatus:
    """Снять состояние воронки одним запросом."""
    now = datetime.now(timezone.utc)

    with SessionLocal() as s:
        last_outreach_at = s.execute(
            select(func.max(Lead.last_outreach_at))
        ).scalar()

        # PITCHED-лиды, у которых human_edited_at прошёл больше часа назад.
        # human_edited_at лежит в enrichment.pain_verdict.human_edited_at —
        # парсим из JSON. Cast → timestamptz.
        pitched_overdue = s.execute(text("""
            SELECT COUNT(*) FROM leads
            WHERE stage = 'pitched'
              AND (enrichment->'pain_verdict'->>'human_edited_at')::timestamptz < :cutoff
        """), {"cutoff": now - PITCHED_GRACE}).scalar() or 0

        # Лиды с навсегда упавшей отправкой — отдельная метрика.
        failed_permanently = s.execute(text("""
            SELECT COUNT(*) FROM leads
            WHERE (enrichment->>'outreach_failed_permanently')::boolean = true
        """)).scalar() or 0

    silent_for: timedelta | None = None
    if last_outreach_at is not None:
        if last_outreach_at.tzinfo is None:
            last_outreach_at = last_outreach_at.replace(tzinfo=timezone.utc)
        silent_for = now - last_outreach_at

    # Условие алерта: канал молчит больше SILENT_THRESHOLD И есть очередь.
    # Если pitched_overdue=0 — паники нет, никто не ждёт отправки.
    # Если silent_for=None (никогда не отправляли) И есть очередь — тоже алерт.
    should_alert = False
    reason = "ok"
    if pitched_overdue > 0:
        if silent_for is None:
            should_alert = True
            reason = (
                f"очередь={pitched_overdue} лидов, ни одной отправки не было — "
                f"канал не запускался?"
            )
        elif silent_for > SILENT_THRESHOLD:
            should_alert = True
            reason = (
                f"очередь={pitched_overdue} лидов, последняя отправка "
                f"{int(silent_for.total_seconds() / 3600)}ч назад"
            )

    return HeartbeatStatus(
        last_outreach_at=last_outreach_at,
        silent_for=silent_for,
        pitched_overdue=pitched_overdue,
        failed_permanently=failed_permanently,
        should_alert=should_alert,
        reason=reason,
    )


def _should_send_alert(now: datetime) -> bool:
    """Cooldown: не чаще одного алерта в ALERT_COOLDOWN."""
    if not _STATE_FILE.exists():
        return True
    try:
        last_iso = _STATE_FILE.read_text().strip()
        last_dt = datetime.fromisoformat(last_iso)
    except (OSError, ValueError):
        return True
    if last_dt.tzinfo is None:
        last_dt = last_dt.replace(tzinfo=timezone.utc)
    return (now - last_dt) >= ALERT_COOLDOWN


def _mark_alert_sent(now: datetime) -> None:
    try:
        _STATE_FILE.write_text(now.isoformat())
    except OSError:
        logger.warning("Heartbeat: не удалось записать {}", _STATE_FILE)


async def _send_telegram(message: str) -> bool:
    """Один POST к Telegram Bot API. False если не настроен/упал."""
    if not (settings.alerts_telegram_bot_token and settings.alerts_telegram_chat_id):
        logger.info("Heartbeat: Telegram-токены не настроены, алерт только в лог")
        return False
    url = (
        f"https://api.telegram.org/bot{settings.alerts_telegram_bot_token}"
        f"/sendMessage"
    )
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            r = await client.post(url, json={
                "chat_id": settings.alerts_telegram_chat_id,
                "text": message,
                "disable_web_page_preview": True,
            })
            if r.status_code != 200:
                logger.warning("Heartbeat: Telegram HTTP {}: {}", r.status_code, r.text[:200])
                return False
            return True
    except httpx.HTTPError as e:
        logger.warning("Heartbeat: Telegram упал: {}", e)
        return False


async def tick() -> HeartbeatStatus:
    """Один проход. Возвращает статус для логов/тестов."""
    status = _check_status()
    logger.info("Heartbeat: {}", status.to_dict())

    if not status.should_alert:
        return status

    now = datetime.now(timezone.utc)
    if not _should_send_alert(now):
        logger.info("Heartbeat: ALERT в cooldown, не шлём")
        return status

    message = (
        f"⚠️ AI-SDR Heartbeat\n\n"
        f"Канал outreach молчит: {status.reason}.\n\n"
        f"Метрики:\n"
        f"• Очередь PITCHED >{int(PITCHED_GRACE.total_seconds()/3600)}ч: "
        f"{status.pitched_overdue}\n"
        f"• Permanent failures: {status.failed_permanently}\n"
        f"• Last outreach: {status.last_outreach_at}\n\n"
        f"Что проверить: токен канала, Inbox/Streamlit, логи backend."
    )
    sent = await _send_telegram(message)
    if sent:
        _mark_alert_sent(now)
    return status


async def watch(interval_seconds: int) -> None:
    """Бесконечный цикл (для systemd-сервиса)."""
    logger.info("Heartbeat: watch-режим, тик каждые {} секунд", interval_seconds)
    while True:
        try:
            await tick()
        except Exception:  # noqa: BLE001 — защита от падений в долгом цикле
            logger.exception("Heartbeat: ошибка в tick")
        await asyncio.sleep(interval_seconds)


# ---------------------------------------------------------------- CLI


if __name__ == "__main__":
    """python -m backend.agents.outreach.heartbeat            # один тик и выход
    python -m backend.agents.outreach.heartbeat --watch 300    # каждые 5 минут"""
    args = sys.argv[1:]
    if "--watch" in args:
        idx = args.index("--watch")
        interval = int(args[idx + 1]) if idx + 1 < len(args) else 300
        asyncio.run(watch(interval))
    else:
        status = asyncio.run(tick())
        print(json.dumps(status.to_dict(), ensure_ascii=False, indent=2))
