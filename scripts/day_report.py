"""Расклад дня по продажам: кому ушло, что сломалось, что ждёт Михаила, что повторить.

Только чтение базы. Запуск на проде (веб-консоль, root):
    cd /home/aisdr/app && docker compose -f docker-compose.prod.yml exec -T backend python scripts/day_report.py
Дата по Москве; без аргумента — сегодня, иначе `2026-11-16`.
"""
from __future__ import annotations

import sys
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import AssistantJob, Prospect, ProspectEvent, ProspectStatus
from backend.services.prospect_tracking import MSK

KIND = {"letters": "письмо", "research": "разбор", "followup": "дожим", "niches": "анализ ниш"}


def _utc(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _msk(at: datetime | str) -> str:
    at = datetime.fromisoformat(at) if isinstance(at, str) else at
    return _utc(at).astimezone(MSK).strftime("%H:%M")


def build(db: Session, day: date) -> str:
    """Текст расклада за сутки `day` (МСК)."""
    start = datetime.combine(day, time(0), tzinfo=MSK)
    end = start + timedelta(days=1)

    def today(at: Any) -> bool:
        if not at:
            return False
        at = datetime.fromisoformat(at) if isinstance(at, str) else at
        return start <= _utc(at) < end

    cards = {p.id: p for p in db.scalars(select(Prospect))}
    events: dict[Any, list[tuple[str, datetime]]] = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)):
        events.setdefault(pid, []).append((kind, _utc(at)))

    def marks(pid: Any) -> str:
        kinds = {k for k, _ in events.get(pid, [])}
        out = [m for k, m in (("opened", "👁 открыл"), ("clicked", "🔗 перешёл"), ("replied", "💬 ответил"),
                              ("bounced", "❌ не доставлено")) if k in kinds]
        return ", ".join(out) or "пока тихо"

    lines = [f"📊 Расклад за {day:%d.%m} (время МСК)", ""]

    sent = []
    for p in cards.values():
        letters = p.letters or {}
        s = letters.get("sent") or {}
        if today(s.get("at")):
            how = f"в {s['channel']}" if s.get("channel") else f"на {s.get('to')}"
            sent.append(f"• {_msk(s['at'])} {p.name} — {how} «{s.get('subject') or ''}» → {marks(p.id)}")
        fu = (letters.get("followup") or {}).get("sent") or {}
        if today(fu.get("at")):
            sent.append(f"• {_msk(fu['at'])} {p.name} — дожим на {fu.get('to')} → {marks(p.id)}")
    lines += [f"✅ Ушло ({len(sent)}):"] + (sorted(sent) or ["• ничего"]) + [""]

    replied = [f"• {cards[pid].name}" for pid, ev in events.items()
               if pid in cards and any(k == "replied" and start <= at < end for k, at in ev)]
    bounced = [f"• {cards[pid].name} ({(cards[pid].letters or {}).get('sent', {}).get('to')})"
               for pid, ev in events.items() if pid in cards and any(k == "bounced" and start <= at < end for k, at in ev)]
    if replied:
        lines += ["💬 Ответили:"] + replied + [""]
    if bounced:
        lines += ["❌ Не доставлено (адрес неверный — искать другой контакт):"] + bounced + [""]

    failed: dict[Any, AssistantJob] = {}
    for j in db.scalars(select(AssistantJob).where(AssistantJob.status == "failed")
                        .order_by(AssistantJob.finished_at)):
        if today(j.finished_at):
            failed[(j.prospect_id, j.kind)] = j
    if failed:
        lines.append(f"⚠️ Сбои исполнителя ({len(failed)}):")
        for (pid, kind), j in failed.items():
            p = cards.get(pid)
            now = p.status.value if p else "—"
            lines.append(f"• {p.name if p else (j.args or {}).get('cities', '—')} — {KIND.get(kind, kind)}: "
                         f"{(j.error or '')[:160]} · сейчас: {now}")
        lines.append("")

    def names(status: ProspectStatus, cond=lambda p: True) -> list[str]:
        return [p.name for p in cards.values() if p.status == status and cond(p)]

    drafted_mail = names(ProspectStatus.DRAFTED, lambda p: bool(p.email))
    drafted_msg = names(ProspectStatus.DRAFTED, lambda p: not p.email)
    lines += ["🕓 Ждут вас:",
              f"• Отправить письмо ({len(drafted_mail)}): {', '.join(drafted_mail) or '—'}",
              f"• Отправить в мессенджер, почты нет ({len(drafted_msg)}): {', '.join(drafted_msg) or '—'}",
              f"• Выбрать зацепки ({len(names(ProspectStatus.RESEARCHED))}): "
              f"{', '.join(names(ProspectStatus.RESEARCHED)) or '—'}"]
    fu_ready = [p.name for p in cards.values()
                if ((p.letters or {}).get("followup") or {}).get("draft") and not (p.letters["followup"].get("sent"))]
    if fu_ready:
        lines.append(f"• Отправить дожим ({len(fu_ready)}): {', '.join(fu_ready)}")
    chosen = names(ProspectStatus.CHOSEN, lambda p: not (p.letters or {}).get("sent"))
    lines += [f"• Пишется письмо ({len(chosen)}): {', '.join(chosen) or '—'}", ""]

    repeat = []
    for (pid, kind), j in failed.items():
        p = cards.get(pid)
        if p and kind == "letters" and p.status == ProspectStatus.CHOSEN and not (p.letters or {}).get("sent"):
            repeat.append(f"• {p.name} — письмо не написано: нажмите выбор зацепки ещё раз")
        if p and kind == "research" and p.status == ProspectStatus.QUEUED:
            repeat.append(f"• {p.name} — разбор не вышел: отметьте «Разобрать» ещё раз или пропустите")
    odd = names(ProspectStatus.CHOSEN, lambda p: bool((p.letters or {}).get("sent")))
    repeat += [f"• {n} — письмо уже ушло, а выбор нажат повторно: ничего делать не нужно" for n in odd]
    lines += ["🔁 Повторить:"] + (repeat or ["• нечего"])
    return "\n".join(lines)


def main() -> None:
    """Печатает расклад за сегодня (МСК) или за дату из аргумента."""
    from backend.db.session import SessionLocal
    day = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else datetime.now(MSK).date()
    with SessionLocal() as db:
        print(build(db, day))


if __name__ == "__main__":
    main()
