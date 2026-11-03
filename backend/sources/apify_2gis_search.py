"""Поиск бизнесов в 2ГИС по нише и городу через Apify — для Hunter «Найти по картам».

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


def build_input(niche: str, city: str, max_items: int) -> dict[str, Any]:
    """Вход актора: один запрос ниши в одном городе."""
    return {"query": [niche], "locationQuery": city, "maxItems": max_items,
            "includeContacts": True, "language": "ru", "domain": "2gis.ru"}


async def search(niche: str, city: str, max_items: int) -> SearchOutcome:
    """Ищет карточки по нише в городе.

    Args:
        niche: запрос как в 2ГИС («мебель на заказ»).
        city: город («Пермь»).
        max_items: потолок карточек.

    Returns:
        Карточки, id запуска, фактическое списание или ошибка.
    """
    if not settings.apify_token:
        return SearchOutcome(error="apify_token_missing")
    headers = {"Authorization": f"Bearer {settings.apify_token}", "Content-Type": "application/json"}
    params = {"maxTotalChargeUsd": USD_PER_START + max_items * USD_PER_CARD,
              "timeout": settings.apify_run_timeout_s}
    try:
        async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
            resp = await _post_with_backoff(client, f"{API_BASE}/acts/{settings.apify_actor_2gis}/runs",
                                            headers, params, build_input(niche, city, max_items))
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
        logger.warning("apify_2gis_search: {} / {}: {}", niche, city, exc)
        return SearchOutcome(error="apify_network")
