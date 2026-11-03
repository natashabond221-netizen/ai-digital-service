"""Поиск бизнесов в 2ГИС и Яндекс Картах по нише и городу через Apify — Hunter «Найти по картам».

В отличие от `apify_places` (сверка конкретной компании по названию), здесь
актор ищет всех по запросу ниши в городе. Запуск и ожидание — общие с
`apify_places`. Fail-soft: наружу не бросает, ошибка в `error`.
Схема: docs/superpowers/specs/2026-11-03-hunter-maps-design.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx
from loguru import logger

from backend.core.settings import settings
from backend.sources.apify_places import API_BASE, HTTP_TIMEOUT_S, _poll_run, _post_with_backoff

USD_PER_CARD = 0.006   # результат $0.003 + контакты $0.0015, с запасом
USD_PER_START = 0.05   # старт $0.03, с запасом


@dataclass
class SearchOutcome:
    """Итог одного запуска актора."""

    items: list[dict[str, Any]] = field(default_factory=list)
    run_id: str | None = None
    charged_usd: float = 0.0
    error: str | None = None


def estimate_usd(cities: int, per_city: int) -> float:
    """Верхняя оценка стоимости прогона — показывается до кнопки."""
    return round(cities * (USD_PER_START + per_city * USD_PER_CARD), 2)


# Домены 2ГИС по странам (схема входа актора, 03.11.2026): Россия и СНГ.
COUNTRY_2GIS = {"ru": "2gis.ru", "kz": "2gis.kz", "kg": "2gis.kg", "uz": "2gis.uz", "by": "2gis.by",
                "am": "2gis.am", "az": "2gis.az", "ge": "2gis.ge", "tj": "2gis.tj"}


def build_input(niche: str, city: str, max_items: int, domain: str = "2gis.ru",
                only_site: bool = True) -> dict[str, Any]:
    """Вход актора 2ГИС: один запрос ниши в одном городе.

    `filterHasSite` — 2ГИС сам отдаёт только компании с сайтом: не платим за
    карточки «только телефон».
    """
    payload = {"query": [niche], "locationQuery": city, "maxItems": max_items,
               "includeContacts": True, "language": "ru", "domain": domain}
    if only_site:
        payload["filterHasSite"] = True
    return payload


def build_input_yandex(niche: str, city: str, max_items: int) -> dict[str, Any]:
    """Вход актора Яндекс Карт. Фильтра «есть сайт» у актора нет; город — строкой (и для СНГ)."""
    return {"query": [niche], "locations": city, "maxItems": max_items,
            "language": "RU", "mapsDomain": "yandex.ru"}


async def search(niche: str, city: str, max_items: int, domain: str = "2gis.ru",
                 only_site: bool = True) -> SearchOutcome:
    """Ищет карточки 2ГИС по нише в городе.

    Args:
        niche: запрос как в 2ГИС («мебель на заказ»).
        city: город («Пермь», «Алматы»).
        max_items: потолок карточек.
        domain: домен 2ГИС страны (COUNTRY_2GIS).
        only_site: только компании с сайтом.

    Returns:
        Карточки, id запуска, фактическое списание или ошибка.
    """
    return await run_actor(settings.apify_actor_2gis,
                           build_input(niche, city, max_items, domain, only_site), max_items)


async def search_yandex(niche: str, city: str, max_items: int) -> SearchOutcome:
    """Ищет карточки Яндекс Карт по нише в городе (сайт — список, почты нет)."""
    return await run_actor(settings.apify_actor_yandex, build_input_yandex(niche, city, max_items), max_items)


async def run_actor(actor: str, payload: dict[str, Any], max_items: int) -> SearchOutcome:
    """Запуск актора, ожидание и чтение датасета — общее для 2ГИС и Яндекса."""
    if not settings.apify_token:
        return SearchOutcome(error="apify_token_missing")
    headers = {"Authorization": f"Bearer {settings.apify_token}", "Content-Type": "application/json"}
    params = {"maxTotalChargeUsd": USD_PER_START + max_items * USD_PER_CARD,
              "timeout": settings.apify_run_timeout_s}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
            resp = await _post_with_backoff(client, f"{API_BASE}/acts/{actor}/runs",
                                            headers, params, payload)
            if resp.status_code in (401, 403):
                return SearchOutcome(error="apify_auth")
            if resp.status_code >= 400:
                return SearchOutcome(error=f"apify_http_{resp.status_code}")
            run_id = ((resp.json() or {}).get("data") or {}).get("id")
            if not run_id:
                return SearchOutcome(error="no_run_id")
            status, charged = await _poll_run(client, run_id, headers)
            # ABORTED/TIMED-OUT тоже читаем: оплаченные карточки уже в датасете (06.08).
            if status not in ("SUCCEEDED", "ABORTED", "TIMED-OUT", "TIMED_OUT"):
                return SearchOutcome(run_id=run_id, charged_usd=charged, error="actor_failed")
            items = await client.get(f"{API_BASE}/actor-runs/{run_id}/dataset/items",
                                     headers=headers, params={"format": "json", "clean": "true"})
            data = items.json() if items.status_code < 400 else []
            err = None if status == "SUCCEEDED" else f"actor_{status.lower()}"
            return SearchOutcome(items=data if isinstance(data, list) else [], run_id=run_id,
                                 charged_usd=charged, error=err)
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("apify_2gis_search: {} {}: {}", actor, payload.get("query"), exc)
        return SearchOutcome(error="apify_network")
