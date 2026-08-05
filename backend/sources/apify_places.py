"""Apify → 2ГИС-карточки как источник контактов (спека 2026-08-04).

Актор `m_mamaev/2gis-places-scraper` ищет **по названию**, поиска по ИНН у него
нет — верификацию делаем сами (`backend/sources/name_match.py`).

Особенности, из которых вырос дизайн:
- `PAY_PER_EVENT`: старт актора $0.03 против $0.003 за результат → работаем
  батчами, а не по лиду;
- `run-sync-get-dataset-items` ограничен 60 секундами, а деньги при таймауте уже
  списаны → async-запуск + поллинг статуса;
- `locationQuery` один на запуск → батч однороден по городу;
- инвариант: в `results` есть ключ на **каждый** запрошенный ИНН, иначе
  «не найдено» не отличить от «актор упал на середине».

Модуль fail-soft: наружу не бросает никогда, всё уходит в `batch_error`.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from loguru import logger

from backend.core.settings import settings
from backend.sources.name_match import Candidate, match_candidates

API_BASE = "https://api.apify.com/v2"
# Ключ источника в enrichment.contact_search.sources_results (и в TTL-проверке).
SOURCE_KEY = "apify_2gis"
POLL_INTERVAL_S = 5.0
MAX_RETRIES_429 = 2
HTTP_TIMEOUT_S = 30.0
# Сколько карточек актор возвращает на один поисковый запрос батча.
MAX_ITEMS_PER_QUERY = 5


@dataclass
class BatchItem:
    """Лид, отправляемый в батч."""
    inn: str
    name: str
    city: str | None = None
    address_hint: str | None = None


@dataclass
class ApifyPlacesResult:
    """Результат по одному лиду."""
    fetched_at: str
    found: bool = False
    matched: bool = False
    match_score: float = 0.0
    match_reason: str | None = None
    website: str | None = None
    emails: list[str] = field(default_factory=list)
    phones: list[str] = field(default_factory=list)
    socials: dict[str, str] = field(default_factory=dict)
    address: str | None = None
    rubrics: list[str] = field(default_factory=list)
    reviews_count: int | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ApifyBatchOutcome:
    """Итог одного запуска актора на пачку лидов."""
    results: dict[str, ApifyPlacesResult] = field(default_factory=dict)
    run_id: str | None = None
    charged_usd: float = 0.0
    batch_error: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty_results(
    items: list[BatchItem],
    reason: str | None,
    error: str | None = None,
) -> dict[str, ApifyPlacesResult]:
    """Ключ на каждый ИНН даже при полном отказе батча (инвариант §5.1)."""
    return {
        it.inn: ApifyPlacesResult(fetched_at=_now(), match_reason=reason, error=error)
        for it in items
    }


def build_actor_input(items: list[BatchItem], city: str | None) -> dict[str, Any]:
    """Собрать вход актора для однородного по городу батча.

    Args:
        items: лиды батча.
        city: город батча; None — батч без `locationQuery` (риск матчинга выше).

    Returns:
        dict входа актора.
    """
    payload: dict[str, Any] = {
        "query": [it.name for it in items],
        "maxItems": MAX_ITEMS_PER_QUERY * max(len(items), 1),
        "includeContacts": True,
        "language": "ru",
        # ⚠ Полное имя домена, НЕ код страны. Живая проба 2026-08-04: при
        # "ru" актор отбивает запуск с 400 `invalid-input` («must be equal to
        # one of the allowed values: "", "2gis.ru", "2gis.am", ...»). Прогон
        # 6d37e0bb на проде дал apify_errors=1 при 4 lookups именно поэтому.
        "domain": "2gis.ru",
    }
    if city:
        payload["locationQuery"] = city
    return payload


def _as_list(value: Any) -> list[str]:
    if not value:
        return []
    if isinstance(value, str):
        return [value]
    return [str(v) for v in value if v]


def _first_or_none(value: Any) -> str | None:
    """Первое непустое значение. Карточка отдаёт сайт списком, иногда строкой."""
    items = _as_list(value)
    return items[0] if items else None


def _candidate_from_row(row: dict[str, Any]) -> Candidate:
    # Живая проба 2026-08-04: карточка отдаёт `title`, а `city` у филиалов в
    # области — null (есть только `region`). Порядок источников города:
    # city -> region -> address, иначе сверка города в матчинге не срабатывает.
    return Candidate(
        name=str(row.get("title") or row.get("name") or ""),
        inn=str(row.get("inn")) if row.get("inn") else None,
        city=row.get("city") or row.get("region") or row.get("address"),
        address=row.get("address") or row.get("address_name"),
        raw=row,
    )


def _fill_contacts(result: ApifyPlacesResult, row: dict[str, Any]) -> None:
    """Перелить контакты карточки в результат. Только для принятого матча.

    ⚠ `url` — это страница КАРТОЧКИ в справочнике (https://2gis.ru/.../firm/...),
    она заполнена всегда. Брать её как сайт компании нельзя: http_probe пошёл бы
    скрести 2gis.ru вместо сайта клиента, а маршрутизация решила бы «сайт есть»
    там, где его нет, и лид не попал бы в PHONE_ONLY. Сайт — только `website`,
    и он приходит СПИСКОМ (проверено живьём: ['http://ssn-sp.ru']).
    """
    result.website = _first_or_none(row.get("website"))
    result.emails = [e.lower() for e in _as_list(row.get("emails") or row.get("email"))]
    # Телефон в карточке — `phoneValue` (`phoneText` — то же, но для показа).
    result.phones = _as_list(
        row.get("phoneValue") or row.get("phones") or row.get("phone")
    )
    socials = row.get("socials") or {}
    if isinstance(socials, dict):
        result.socials = {k: str(v) for k, v in socials.items() if v}
    result.address = row.get("address") or row.get("address_name")
    result.rubrics = _as_list(row.get("rubrics"))
    reviews = row.get("reviews_count") or row.get("reviewsCount")
    result.reviews_count = int(reviews) if isinstance(reviews, (int, float)) else None


def match_batch(
    items: list[BatchItem],
    dataset: list[dict[str, Any]],
) -> dict[str, ApifyPlacesResult]:
    """Сопоставить выдачу актора с лидами батча.

    Чистая функция: без сети и БД, полностью тестируема на фикстурах.

    Args:
        items: лиды, отправленные в батч.
        dataset: строки датасета актора.

    Returns:
        inn -> ApifyPlacesResult. Ключ есть для КАЖДОГО запрошенного ИНН.
    """
    candidates = [_candidate_from_row(r) for r in dataset if isinstance(r, dict)]
    out: dict[str, ApifyPlacesResult] = {}

    for item in items:
        res = ApifyPlacesResult(fetched_at=_now())
        outcome = match_candidates(
            target_name=item.name,
            target_city=item.city,
            target_inn=item.inn,
            target_address=item.address_hint,
            candidates=candidates,
            min_score=settings.apify_min_match_score,
        )
        res.match_reason = outcome.match_reason
        res.match_score = outcome.score
        res.found = outcome.match_reason != "not_found"
        res.matched = outcome.matched
        if outcome.matched and outcome.candidate is not None:
            _fill_contacts(res, outcome.candidate.raw)
        out[item.inn] = res
    return out


async def lookup_batch(items: list[BatchItem], city: str | None) -> ApifyBatchOutcome:
    """Найти карточки 2ГИС для пачки лидов одним запуском актора.

    Никогда не бросает наружу: любая ошибка — в `batch_error`, а `results`
    всё равно содержит ключ на каждый запрошенный ИНН.

    Args:
        items: лиды батча (однородные по городу).
        city: город батча или None.

    Returns:
        ApifyBatchOutcome с результатами, run_id и фактическим списанием.
    """
    if not items:
        return ApifyBatchOutcome()
    if not settings.apify_enabled:
        return ApifyBatchOutcome(
            results=_empty_results(items, "disabled"), batch_error="disabled"
        )
    if not settings.apify_token:
        return ApifyBatchOutcome(
            results=_empty_results(items, "no_token"), batch_error="no_token"
        )

    try:
        return await _run_actor(items, city)
    except Exception as e:  # noqa: BLE001 — источник обязан быть fail-soft
        logger.exception("apify_places: батч упал ({} лидов)", len(items))
        return ApifyBatchOutcome(
            results=_empty_results(items, "error", error=f"{type(e).__name__}: {e}"),
            batch_error=f"{type(e).__name__}",
        )


async def _run_actor(items: list[BatchItem], city: str | None) -> ApifyBatchOutcome:
    headers = {
        "Authorization": f"Bearer {settings.apify_token}",
        "Content-Type": "application/json",
    }
    actor = settings.apify_actor_2gis
    params = {
        "maxTotalChargeUsd": settings.apify_max_charge_per_run_usd,
        "timeout": settings.apify_run_timeout_s,
    }
    payload = build_actor_input(items, city)

    async with httpx.AsyncClient(timeout=HTTP_TIMEOUT_S) as client:
        resp = await _post_with_backoff(
            client, f"{API_BASE}/acts/{actor}/runs", headers, params, payload
        )
        if resp.status_code in (401, 403):
            logger.warning("apify_places: {} — токен не принят", resp.status_code)
            return ApifyBatchOutcome(
                results=_empty_results(items, "apify_auth"), batch_error="apify_auth"
            )
        if resp.status_code >= 400:
            return ApifyBatchOutcome(
                results=_empty_results(items, "apify_http"),
                batch_error=f"apify_http_{resp.status_code}",
            )

        run = (resp.json() or {}).get("data") or {}
        run_id = run.get("id")
        if not run_id:
            return ApifyBatchOutcome(
                results=_empty_results(items, "no_run_id"), batch_error="no_run_id"
            )

        status, charged = await _poll_run(client, run_id, headers)
        if status != "SUCCEEDED":
            # Старт уже оплачен даже при падении — телеметрия должна это видеть.
            return ApifyBatchOutcome(
                results=_empty_results(items, "actor_failed"),
                run_id=run_id,
                charged_usd=charged,
                batch_error="actor_failed" if status != "TIMED_OUT" else "actor_timeout",
            )

        items_resp = await client.get(
            f"{API_BASE}/actor-runs/{run_id}/dataset/items",
            headers=headers,
            params={"format": "json", "clean": "true"},
        )
        if items_resp.status_code >= 400:
            return ApifyBatchOutcome(
                results=_empty_results(items, "dataset_error"),
                run_id=run_id,
                charged_usd=charged,
                batch_error=f"dataset_http_{items_resp.status_code}",
            )
        dataset = items_resp.json() or []
        if not isinstance(dataset, list):
            dataset = []

    return ApifyBatchOutcome(
        results=match_batch(items, dataset),
        run_id=run_id,
        charged_usd=charged,
    )


async def _post_with_backoff(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    params: dict[str, Any],
    payload: dict[str, Any],
) -> httpx.Response:
    """POST с двумя ретраями на 429."""
    resp = await client.post(url, headers=headers, params=params, json=payload)
    for attempt in range(MAX_RETRIES_429):
        if resp.status_code != 429:
            return resp
        backoff = POLL_INTERVAL_S * (attempt + 1)
        logger.warning("apify_places: 429, backoff {}s", backoff)
        await asyncio.sleep(backoff)
        resp = await client.post(url, headers=headers, params=params, json=payload)
    return resp


async def _poll_run(
    client: httpx.AsyncClient,
    run_id: str,
    headers: dict[str, str],
) -> tuple[str, float]:
    """Дождаться завершения запуска.

    Returns:
        (статус, фактическое списание в USD). Списание берём из ответа API —
        телеметрия по факту, а не по оценке.
    """
    deadline = asyncio.get_event_loop().time() + settings.apify_run_timeout_s
    status = "RUNNING"
    charged = 0.0
    while True:
        resp = await client.get(f"{API_BASE}/actor-runs/{run_id}", headers=headers)
        data = (resp.json() or {}).get("data") or {}
        status = data.get("status") or "UNKNOWN"
        charged = float(
            data.get("usageTotalUsd") or data.get("chargedTotalUsd") or charged or 0.0
        )
        if status not in ("READY", "RUNNING"):
            return status, charged
        if asyncio.get_event_loop().time() >= deadline:
            return "TIMED_OUT", charged
        await asyncio.sleep(POLL_INTERVAL_S)
