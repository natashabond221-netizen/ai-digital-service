"""Hunter «Найти по картам»: 2ГИС → очередь разборов (prospects, status=queued).

Схема: docs/superpowers/specs/2026-11-03-hunter-maps-design.md.
"""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select, update

from backend.agents.hunter.apify_budget import spent_last_24h
from backend.core.settings import settings
from backend.db import session as _session_module
from backend.db.models import HunterJob, Prospect, ProspectStatus
from backend.sources import apify_2gis_search

# Визитки-заглушки вместо сайта (как scripts/rank_leads_2gis.py::_site).
STUB_SITES = ("2gis.biz", "jivo.chat", "tilda.ws", "taplink.cc", "max.ru", "vk.link",
              "pulscen.ru", "2gis.tilda")
CHAIN_MIN_BRANCHES = 3  # как в scripts/rank_leads_2gis.py


def _as_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, (str, int, float)):
        return [str(value)]
    return [str(v) for v in value if v]


def parse_card(row: dict[str, Any], niche: str) -> tuple[str, dict[str, Any] | None]:
    """Карточка 2ГИС → поля prospects.

    Args:
        row: карточка из датасета актора.
        niche: запрос ниши — пишется в карточку для фильтров.

    Returns:
        (вид, поля): вид — site | phone | chain | empty; поля None для chain/empty.
    """
    title = str(row.get("title") or "").strip()
    if not title or not row.get("id"):
        return "empty", None
    branches = (row.get("brand") or {}).get("branchCount") or 0
    if isinstance(branches, (int, float)) and branches >= CHAIN_MIN_BRANCHES:
        return "chain", None
    sites = _as_list(row.get("website"))
    real = [s for s in sites if not any(stub in s for stub in STUB_SITES)]
    socials = {k: _as_list(v)[0] for k, v in (row.get("socials") or {}).items() if _as_list(v)}
    card = {"rating": row.get("totalScore"), "reviews": row.get("reviewsCount"),
            "rubrics": _as_list(row.get("rubrics"))[:5], "socials": socials,
            "url": row.get("url"), "niche": niche, "has_site": bool(real),
            "stub_site": next((s for s in sites if s not in real), None)}
    marks = [f"★{card['rating']} · {card['reviews'] or 0} отзывов" if card["rating"] else "без рейтинга",
             "сайт есть" if real else "только телефон",
             ", ".join(k.upper()[:2] for k in socials) or "без мессенджеров"]
    fields = {
        "source": "2gis", "source_id": str(row["id"]), "name": title,
        "city": row.get("city") or row.get("region"),
        "website": real[0] if real else None,
        "email": (_as_list(row.get("email")) or [None])[0],
        "phone": (_as_list(row.get("phoneValue")) or [None])[0],
        "summary": " · ".join(marks), "razbor": {"card": card},
    }
    return ("site" if real else "phone"), fields


def save_cards(db, rows: list[dict[str, Any]], niche: str, stats: dict[str, Any]) -> None:
    """Пишет карточки в очередь; уже известные (source+id) пропускает.

    Args:
        db: сессия БД.
        rows: карточки одного города.
        niche: запрос ниши.
        stats: счётчики прогона (меняются на месте).
    """
    for row in rows:
        kind, fields = parse_card(row, niche)
        stats["found"] = stats.get("found", 0) + 1
        if fields is None:
            stats[kind] = stats.get(kind, 0) + 1
            continue
        exists = db.scalars(select(Prospect.id).where(
            Prospect.source == "2gis", Prospect.source_id == fields["source_id"])).first()
        if exists:
            stats["duplicates"] = stats.get("duplicates", 0) + 1
            continue
        db.add(Prospect(status=ProspectStatus.QUEUED, **fields))
        stats[f"queued_{kind}"] = stats.get(f"queued_{kind}", 0) + 1
    db.commit()


async def run_maps(job_id: uuid.UUID, niche: str, cities: list[str], per_city: int) -> dict[str, Any]:
    """Прогон по городам: поиск → очередь. Останавливается у дневного бюджета Apify.

    Returns:
        Итоговые счётчики (они же в hunter_jobs.stats).
    """
    stats: dict[str, Any] = {"mode": "maps", "apify_charged_usd": 0.0, "cities_done": [], "errors": []}
    for city in cities:
        planned = apify_2gis_search.estimate_usd(1, per_city)
        if spent_last_24h() + stats["apify_charged_usd"] + planned > settings.apify_daily_budget_usd:
            stats["errors"].append(f"{city}: дневной бюджет Apify")
            break
        out = await apify_2gis_search.search(niche, city, per_city)
        stats["apify_charged_usd"] = round(stats["apify_charged_usd"] + out.charged_usd, 4)
        if out.error:
            stats["errors"].append(f"{city}: {out.error}")
        with _session_module.SessionLocal() as db:
            save_cards(db, out.items, niche, stats)
            db.execute(update(HunterJob).where(HunterJob.id == job_id).values(stats=dict(stats)))
            db.commit()
        stats["cities_done"].append(city)
        logger.info("hunter maps {}: {} карточек, ${}", city, len(out.items), out.charged_usd)
    return stats


def run_maps_job(job_id: uuid.UUID, niche: str, cities: list[str], per_city: int) -> None:
    """Фоновая обёртка (BackgroundTasks): итоговый статус и счётчики — в hunter_jobs."""
    status, error, stats = "done", None, None
    try:
        stats = asyncio.run(run_maps(job_id, niche, cities, per_city))
    except Exception as exc:  # noqa: BLE001 — прогон пишет статус при любом исходе
        logger.exception("hunter maps {} упал", job_id)
        status, error = "failed", str(exc)[:500]
    with _session_module.SessionLocal() as db:
        values = {"status": status, "finished_at": datetime.now(timezone.utc), "error_msg": error}
        if stats is not None:
            values["stats"] = stats
        db.execute(update(HunterJob).where(HunterJob.id == job_id).values(**values))
        db.commit()
