"""Hunter «Найти по картам»: 2ГИС → очередь разборов (prospects, status=queued).

Схема: docs/superpowers/specs/2026-11-03-hunter-maps-design.md.
"""
from __future__ import annotations

import asyncio
import uuid
from urllib.parse import urlparse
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


def clean_site(url: str) -> str:
    """Сайт без рекламных меток: Яндекс отдаёт рекламодателей со ссылкой
    `?yclid=…&utm_…` (проба 03.11) — в письмо и в разбор идёт чистый адрес."""
    parts = urlparse(url if "//" in url else f"http://{url}")
    return f"{parts.scheme}://{parts.netloc}{parts.path}".rstrip("/") or url


def _rating(value: Any) -> float | None:
    """4.900000095 → 4.9 (Яндекс отдаёт float32)."""
    return round(float(value), 1) if isinstance(value, (int, float)) else None


def site_domain(url: str | None) -> str | None:
    """Домен сайта без www — ключ дублей между 2ГИС и Яндексом."""
    if not url:
        return None
    host = urlparse(url if "//" in url else f"http://{url}").netloc.lower()
    return host[4:] if host.startswith("www.") else host or None


def _summary(card: dict[str, Any], has_site: bool, socials: dict[str, str]) -> str:
    marks = [f"★{card['rating']} · {card['reviews'] or 0} отзывов" if card.get("rating") else "без рейтинга",
             "сайт есть" if has_site else "только телефон",
             ", ".join(k.upper()[:2] for k in socials) or "без мессенджеров"]
    return " · ".join(marks)


def parse_yandex_card(row: dict[str, Any], niche: str) -> tuple[str, dict[str, Any] | None]:
    """Карточка Яндекс Карт (актор m_mamaev/yandex-maps-places-scraper) → поля prospects.

    `chain` заполнен у точек сети/бренда — в очередь не берём (проба 03.11: Hoff,
    Lazurit, Ormatek, divan.ru — рекламодатели первыми в выдаче). Почты нет.
    """
    title = str(row.get("title") or "").strip()
    if not title or not row.get("placeId"):
        return "empty", None
    if row.get("chain"):
        return "chain", None
    sites = [clean_site(s) for s in _as_list(row.get("website"))]
    real = [s for s in sites if not any(stub in s for stub in STUB_SITES)]
    socials: dict[str, str] = {}
    for link in row.get("socialLinks") or []:
        href = isinstance(link, dict) and (link.get("href") or link.get("url") or link.get("link"))
        if href:
            kind = {"vkontakte": "vk"}.get(str(link.get("type")), str(link.get("type") or "other"))
            socials.setdefault(kind, href)
    phones = [p.get("number") or p.get("formatted") or p.get("value") for p in row.get("phones") or []
              if isinstance(p, dict)]
    region = row.get("region")
    city = region.get("name") if isinstance(region, dict) else region
    card = {"rating": _rating(row.get("totalScore")), "reviews": row.get("reviewsCount"),
            "rubrics": _as_list(row.get("categories"))[:5], "socials": socials, "url": row.get("url"),
            "niche": niche, "has_site": bool(real), "stub_site": next((s for s in sites if s not in real), None)}
    fields = {"source": "yandex", "source_id": str(row["placeId"]), "name": title,
              "city": city or row.get("address"), "website": real[0] if real else None, "email": None,
              "phone": next((p for p in phones if p), None) or row.get("phone"),
              "summary": _summary(card, bool(real), socials), "razbor": {"card": card}}
    return ("site" if real else "phone"), fields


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
    sites = [clean_site(s) for s in _as_list(row.get("website"))]
    real = [s for s in sites if not any(stub in s for stub in STUB_SITES)]
    socials = {k: _as_list(v)[0] for k, v in (row.get("socials") or {}).items() if _as_list(v)}
    card = {"rating": _rating(row.get("totalScore")), "reviews": row.get("reviewsCount"),
            "rubrics": _as_list(row.get("rubrics"))[:5], "socials": socials,
            "url": row.get("url"), "niche": niche, "has_site": bool(real),
            "stub_site": next((s for s in sites if s not in real), None)}
    fields = {
        "source": "2gis", "source_id": str(row["id"]), "name": title,
        "city": row.get("city") or row.get("region"),
        "website": real[0] if real else None,
        "email": (_as_list(row.get("email")) or [None])[0],
        "phone": (_as_list(row.get("phoneValue")) or [None])[0],
        "summary": _summary(card, bool(real), socials), "razbor": {"card": card},
    }
    return ("site" if real else "phone"), fields


def save_cards(db, rows: list[dict[str, Any]], niche: str, stats: dict[str, Any],
               source: str = "2gis") -> None:
    """Пишет карточки в очередь; уже известные пропускает — по source+id и по домену сайта
    (одна компания есть и в 2ГИС, и в Яндексе).

    Args:
        db: сессия БД.
        rows: карточки одного города.
        niche: запрос ниши.
        stats: счётчики прогона (меняются на месте).
        source: "2gis" | "yandex".
    """
    parse = parse_yandex_card if source == "yandex" else parse_card
    known_domains = {site_domain(w) for w in db.scalars(select(Prospect.website)).all() if w}
    for row in rows:
        # Образец сырых форматов — чтобы по итогам прогона видеть, как актор их отдаёт.
        for key in ("socialLinks", "chain"):
            val = row.get(key)
            sample = val[0] if isinstance(val, list) and val else val
            if isinstance(sample, dict) and f"sample_{key}" not in stats:
                stats[f"sample_{key}"] = sorted(sample)[:10]
        kind, fields = parse(row, niche)
        stats["found"] = stats.get("found", 0) + 1
        if fields is None:
            stats[kind] = stats.get(kind, 0) + 1
            continue
        exists = db.scalars(select(Prospect.id).where(
            Prospect.source == fields["source"], Prospect.source_id == fields["source_id"])).first()
        domain = site_domain(fields["website"])
        if exists or (domain and domain in known_domains):
            stats["duplicates"] = stats.get("duplicates", 0) + 1
            continue
        if domain:
            known_domains.add(domain)
        db.add(Prospect(status=ProspectStatus.QUEUED, **fields))
        stats[f"queued_{kind}"] = stats.get(f"queued_{kind}", 0) + 1
    db.commit()


async def run_maps(job_id: uuid.UUID, niche: str, cities: list[str], per_city: int,
                   sources: tuple[str, ...] = ("2gis",), country: str = "ru",
                   only_site: bool = True) -> dict[str, Any]:
    """Прогон по городам и источникам: поиск → очередь. Стоп у дневного бюджета Apify.

    Args:
        job_id: id прогона в hunter_jobs.
        niche: запрос ниши.
        cities: города.
        per_city: карточек на город и источник.
        sources: "2gis", "yandex".
        country: страна 2ГИС (apify_2gis_search.COUNTRY_2GIS); Яндекс ищет по названию города.
        only_site: 2ГИС отдаёт только с сайтом (у Яндекса такого фильтра нет).

    Returns:
        Итоговые счётчики (они же в hunter_jobs.stats).
    """
    stats: dict[str, Any] = {"mode": "maps", "apify_charged_usd": 0.0, "cities_done": [], "errors": []}
    domain = apify_2gis_search.COUNTRY_2GIS.get(country, "2gis.ru")
    for city in cities:
        for source in sources:
            planned = apify_2gis_search.estimate_usd(1, per_city)
            if spent_last_24h() + stats["apify_charged_usd"] + planned > settings.apify_daily_budget_usd:
                stats["errors"].append(f"{city} ({source}): дневной бюджет Apify")
                return stats
            if source == "yandex":
                out = await apify_2gis_search.search_yandex(niche, city, per_city)
            else:
                out = await apify_2gis_search.search(niche, city, per_city, domain, only_site)
            stats["apify_charged_usd"] = round(stats["apify_charged_usd"] + out.charged_usd, 4)
            stats[f"charged_{source}"] = round(stats.get(f"charged_{source}", 0.0) + out.charged_usd, 4)
            if out.error:
                stats["errors"].append(f"{city} ({source}): {out.error}")
            with _session_module.SessionLocal() as db:
                save_cards(db, out.items, niche, stats, source)
                db.execute(update(HunterJob).where(HunterJob.id == job_id).values(stats=dict(stats)))
                db.commit()
            logger.info("hunter maps {} {}: {} карточек, ${}", source, city, len(out.items), out.charged_usd)
        stats["cities_done"].append(city)
    return stats


def run_maps_job(job_id: uuid.UUID, niche: str, cities: list[str], per_city: int,
                 sources: tuple[str, ...] = ("2gis",), country: str = "ru", only_site: bool = True) -> None:
    """Фоновая обёртка (BackgroundTasks): итоговый статус и счётчики — в hunter_jobs."""
    status, error, stats = "done", None, None
    try:
        stats = asyncio.run(run_maps(job_id, niche, cities, per_city, tuple(sources), country, only_site))
    except Exception as exc:  # noqa: BLE001 — прогон пишет статус при любом исходе
        logger.exception("hunter maps {} упал", job_id)
        status, error = "failed", str(exc)[:500]
    with _session_module.SessionLocal() as db:
        values = {"status": status, "finished_at": datetime.now(timezone.utc), "error_msg": error}
        if stats is not None:
            values["stats"] = stats
        db.execute(update(HunterJob).where(HunterJob.id == job_id).values(**values))
        db.commit()
