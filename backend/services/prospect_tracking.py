"""Трекинг письма по разбору: трекинг-ссылки, пиксель, события, строка статуса.

Ссылки в HTML-версии письма идут через наш редирект `/t/c/<token>/<n>` —
адреса хранятся у нас (letters.sent.links), поэтому чужой адрес через
редирект не подсунуть. Картинка 1×1 `/t/o/<token>.gif` даёт «открыто ≈»:
почтовики то грузят картинки сами, то не грузят вовсе.
"""
from __future__ import annotations

import re
import secrets
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.channels.email_smtp import _URL, _ХВОСТ, _в_html
from backend.core.settings import settings
from backend.db.models import Prospect, ProspectEvent, ProspectStatus

MSK = timezone(timedelta(hours=3))
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Порядок в строке статуса и подписи.
_STEPS = [("opened", "👁 Открыто ≈"), ("clicked", "🔗 Перешёл"), ("replied", "💬 Ответил")]


def new_token() -> str:
    """Случайная метка письма (не угадать перебором)."""
    return secrets.token_urlsafe(16)


def _links(text: str) -> list[str]:
    """Адреса из текста в порядке появления, без повторов и хвостовой пунктуации."""
    out: list[str] = []
    for m in _URL.finditer(text):
        url = m.group(1).rstrip(_ХВОСТ)
        if url and url not in out:
            out.append(url)
    return out


def tracked_html(body: str, token: str) -> tuple[str, list[str]]:
    """HTML письма со ссылками через редирект и пикселем в конце.

    Args:
        body: текст письма.
        token: метка письма.

    Returns:
        HTML и список исходных адресов (номер в списке = номер в редиректе).
    """
    links = _links(body)
    base = settings.api_base_url.rstrip("/")
    html = _в_html(body, lambda url: f"{base}/t/c/{token}/{links.index(url)}")
    pixel = (f'<img src="{base}/t/o/{token}.gif" width="1" height="1" alt="" '
             'style="display:block;border:0">')
    return html + "\n" + pixel, links


def tracked_text(body: str, token: str) -> tuple[str, list[str]]:
    """Текст для мессенджера: адреса заменены трекинг-ссылками (там нет HTML, ссылка видна целиком).

    Returns:
        Текст и список исходных адресов (номер в списке = номер в редиректе).
    """
    links = _links(body)
    base = settings.api_base_url.rstrip("/")

    def _sub(m: re.Match) -> str:
        url = m.group(1)
        tail = ""
        while url and url[-1] in _ХВОСТ:
            tail, url = url[-1] + tail, url[:-1]
        return f"{base}/t/c/{token}/{links.index(url)}{tail}" if url in links else m.group(0)
    return _URL.sub(_sub, body), links


def record(db: Session, prospect_id: uuid.UUID, kind: str, detail: dict | None = None) -> None:
    """Пишет событие письма (sent, opened, clicked, replied, bounced)."""
    db.add(ProspectEvent(prospect_id=prospect_id, kind=kind, detail=detail,
                         at=datetime.now(timezone.utc)))
    db.commit()


def mark_bounced(db: Session, raw: str) -> list[str]:
    """Отказ доставки: находит отправленные разборы по адресам из отчёта.

    Args:
        db: сессия БД.
        raw: письмо-отказ целиком (адрес получателя — в отчёте или вложении).

    Returns:
        Названия компаний, которым поставлено «не доставлено».
    """
    addrs = {a.lower() for a in _EMAIL.findall(raw)}
    if not addrs:
        return []
    found = db.scalars(select(Prospect).where(Prospect.status.in_([ProspectStatus.SENT, ProspectStatus.REPLIED]),
                                              func.lower(Prospect.email).in_(addrs))).all()
    for p in found:
        record(db, p.id, "bounced")
        logger.warning("prospect письмо не доставлено: {} {}", p.name, p.email)
    return [p.name for p in found]


def _utc(at: datetime) -> datetime:
    """SQLite отдаёт время без зоны; пишем всегда UTC."""
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _fmt(at: datetime) -> str:
    """Время события по Москве: «05.11 08:23»."""
    return _utc(at).astimezone(MSK).strftime("%d.%m %H:%M")


def status_line(events: Iterable[tuple[str, datetime]]) -> str | None:
    """Строка статуса письма для карточки: по первому событию каждого вида.

    Args:
        events: пары (вид, время).

    Returns:
        «Отправлено … → 👁 Открыто ≈ … → 🔗 Перешёл … → 💬 Ответил …» или
        «Отправлено … → ❌ Не доставлено …»; None, если письмо не отправлялось.
    """
    first: dict[str, datetime] = {}
    for kind, at in sorted(events, key=lambda e: _utc(e[1])):
        first.setdefault(kind, at)
    if "sent" not in first:
        return None
    parts = [f"Отправлено {_fmt(first['sent'])}"]
    if "bounced" in first:
        return " → ".join(parts + [f"❌ Не доставлено {_fmt(first['bounced'])}"])
    parts += [f"{label} {_fmt(first[k])}" for k, label in _STEPS if k in first]
    return " → ".join(parts)


# --- вкладка «✉️ Письма» (18.11): все письма заказчикам за период --------------------------------

# Общие ящики: их часто никто не разбирает (Постмастер Mail.ru 18.11: доставлено 100%, прочитано 0 из 38).
SHARED_BOXES = {"info", "office", "mail", "sales", "zakaz", "order", "orders", "hello", "contact", "contacts",
                "support", "admin", "manager", "reklama", "post", "secretary", "priem", "kontakt", "shop"}
_RANK = {"bounced": 0, "opened": 2, "clicked": 3, "replied": 4}
LETTER_STATUS = {"sent": "📤 Отправлено", "bounced": "❌ Не доставлено", "opened": "👁 Открыто ≈",
                 "clicked": "🔗 Перешёл", "replied": "💬 Ответил"}


def is_shared_box(email: str) -> bool:
    """Общий ящик (info@, office@ …), а не личный адрес."""
    local = email.split("@", 1)[0].lower()
    return local in SHARED_BOXES or local.rstrip("0123456789") in SHARED_BOXES


def letters_report(db: Session, start: datetime, end: datetime) -> dict:
    """Письма заказчикам, отправленные в [start, end): строки и счётчики.

    Статус письма — лучшее событие после его отправки (первому письму — до дожима, дожиму — после).
    Отметки «отправил в мессенджер» — не письма: только счётчик.

    Returns:
        {"rows": [...], "totals": {...}} — строки новые сверху.
    """
    events: dict[uuid.UUID, list[tuple[str, datetime]]] = {}
    for pid, kind, at in db.execute(select(ProspectEvent.prospect_id, ProspectEvent.kind, ProspectEvent.at)
                                    .where(ProspectEvent.kind.in_(list(_RANK)))):
        events.setdefault(pid, []).append((kind, _utc(at)))
    rows, messenger = [], 0
    for p in db.scalars(select(Prospect).where(Prospect.letters.is_not(None))):
        letters = p.letters or {}
        first = letters.get("sent") or {}
        fu = (letters.get("followup") or {}).get("sent") or {}
        fu_at = datetime.fromisoformat(fu["at"]) if fu.get("at") else None
        if first.get("channel"):
            messenger += bool(first.get("at")) and start <= datetime.fromisoformat(first["at"]) < end
            continue
        for kind, sent, until in (("первое", first, fu_at), ("дожим", fu, None)):
            if not sent.get("at"):
                continue
            at = datetime.fromisoformat(sent["at"])
            if not start <= at < end:
                continue
            got = {k: t for k, t in sorted(events.get(p.id, []), key=lambda e: e[1], reverse=True)
                   if t >= at and (until is None or t < until)}
            status = max(got, key=_RANK.get, default="sent")
            to = sent.get("to") or p.email or ""
            rows.append({"at": at.isoformat(), "company": p.name, "to": to, "shared": is_shared_box(to),
                         "domain": to.split("@")[-1].lower() if "@" in to else "", "kind": kind,
                         "subject": sent.get("subject") or "", "status": status,
                         "opened_at": got["opened"].isoformat() if "opened" in got else None,
                         "events": sorted(got), "prospect_id": str(p.id)})
    rows.sort(key=lambda r: r["at"], reverse=True)
    # Ответ или переход = письмо прочитано; переход и ответ считаем по самим событиям.
    reached = {"opened": {"opened", "clicked", "replied"}, "clicked": {"clicked"}, "replied": {"replied"}}
    totals = {"sent": len(rows), "first": sum(r["kind"] == "первое" for r in rows),
              "followup": sum(r["kind"] == "дожим" for r in rows),
              "bounced": sum(r["status"] == "bounced" for r in rows),
              "shared": sum(r["shared"] for r in rows), "messenger": messenger}
    totals |= {k: sum(bool(v & set(r["events"])) for r in rows) for k, v in reached.items()}
    return {"rows": rows, "totals": totals}
