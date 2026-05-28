"""2ГИС — парсер публичного catalog API (без подписки DataAPI Plus).

Эндпоинт фронта 2ГИС: catalog.api.2gis.com/3.0/items. Ключ — публичный из их
JS-bundle, ротируется; override через .env TWO_GIS_KEY. Защита от тёзок: берём
карточку только при совпадении org.inn с целевым ИНН.

Анти-бан: 1 RPS, ротация User-Agent, backoff на 429, fail-soft на 403.
Socials сохраняем, но в outreach не пишем (backlog Sprint 15).
"""
from __future__ import annotations

import asyncio
import random
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

CATALOG_URL = "https://catalog.api.2gis.com/3.0/items"
# Публичный ключ фронта 2ГИС. При 401/403 — обновить из JS-bundle сайта 2gis.ru.
DEFAULT_PUBLIC_KEY = "rubnkbk3309"  # PLACEHOLDER: заменить актуальным на этапе manual-test
FIELDS = "items.contact_groups,items.org,items.point,items.address_name,items.rubrics"
PAGE_SIZE = 5
RPS_DELAY_S = 1.0
MAX_RETRIES = 3

KLADR_TO_REGION_ID = {
    "7700000000000": 32,   # Москва
    "5900000000000": 38,   # Пермский край
    "6600000000000": 54,   # Свердловская область
}

USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0 Safari/537.36",
]

_SOCIAL_TYPES = ("vkontakte", "telegram", "instagram", "facebook", "ok", "youtube")


@dataclass
class TwoGisResult:
    fetched_at: str
    found: bool = False
    inn_verified: bool = False
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    director_name: str | None = None
    rubrics: list[str] = field(default_factory=list)
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_items(payload: dict[str, Any], target_inn: str) -> TwoGisResult:
    """Распарсить ответ catalog API. Контакты берём только при совпадении ИНН."""
    result = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
    items = ((payload.get("result") or {}).get("items")) or []
    if not items:
        return result

    chosen = None
    for it in items:
        org = it.get("org") or {}
        if str(org.get("inn") or "") == str(target_inn):
            chosen = it
            break
    if chosen is None:
        result.found = True
        result.inn_verified = False
        return result

    result.found = True
    result.inn_verified = True
    org = chosen.get("org") or {}
    result.director_name = org.get("display_name") or None
    result.rubrics = [r.get("name") for r in (chosen.get("rubrics") or []) if r.get("name")]

    for group in chosen.get("contact_groups") or []:
        for c in group.get("contacts") or []:
            ctype = (c.get("type") or "").lower()
            value = c.get("value") or c.get("url")
            if not value:
                continue
            if ctype == "phone" and value not in result.phones:
                result.phones.append(value)
            elif ctype == "email" and value.lower() not in result.emails:
                result.emails.append(value.lower())
            elif ctype == "website" and not result.website:
                result.website = value
            elif ctype in _SOCIAL_TYPES:
                result.socials.setdefault(ctype, value)
    return result


def _error_result(msg: str) -> TwoGisResult:
    r = TwoGisResult(fetched_at=datetime.now(timezone.utc).isoformat())
    r.error = msg
    return r


async def lookup(inn: str, name: str, region_kladr: str | None = None) -> TwoGisResult:
    """Найти карточку компании в 2ГИС. Сначала по ИНН, потом по name+region.

    Никогда не бросает наружу — всё в result.error.
    """
    try:
        from backend.core.settings import settings
        key = getattr(settings, "twogis_api_key", None) or DEFAULT_PUBLIC_KEY
        paid = bool(getattr(settings, "twogis_paid", False))
    except Exception:
        key = DEFAULT_PUBLIC_KEY
        paid = False

    # Демо-ключ Places API не отдаёт бизнес-карточки (проверено 2026-05-28
    # на ГНИВЦ и АСОИК — found=False). Без платной подписки источник
    # тратит сетевой раунд впустую; пропускаем, цепочка идёт на Perplexity.
    if not paid:
        return _error_result("skipped_no_paid_key")

    region_id = KLADR_TO_REGION_ID.get(region_kladr or "")

    res = await _query(inn, key, region_id, target_inn=inn)
    if res.inn_verified:
        return res
    if name:
        res2 = await _query(name, key, region_id, target_inn=inn)
        if res2.inn_verified:
            return res2
        return res2 if res2.found else res
    return res


async def _query(q: str, key: str, region_id: int | None, target_inn: str) -> TwoGisResult:
    params = {"q": q, "key": key, "fields": FIELDS, "page_size": PAGE_SIZE}
    if region_id is not None:
        params["region_id"] = region_id
    headers = {"User-Agent": random.choice(USER_AGENTS), "Accept": "application/json"}

    for attempt in range(MAX_RETRIES):
        await asyncio.sleep(RPS_DELAY_S)
        try:
            async with httpx.AsyncClient(timeout=15.0, headers=headers) as client:
                resp = await client.get(CATALOG_URL, params=params)
            if resp.status_code == 429:
                backoff = 2 ** attempt
                logger.warning("2gis 429, backoff {}s (attempt {})", backoff, attempt + 1)
                await asyncio.sleep(backoff)
                continue
            if resp.status_code in (401, 403):
                logger.warning("2gis {} — возможно ключ протух", resp.status_code)
                return _error_result("2gis_blocked")
            resp.raise_for_status()
            return parse_items(resp.json(), target_inn=target_inn)
        except (httpx.HTTPError, ValueError) as e:
            logger.warning("2gis fetch failed for {!r}: {}", q, e)
            return _error_result(f"{type(e).__name__}: {e}")
    return _error_result("429_exhausted")
