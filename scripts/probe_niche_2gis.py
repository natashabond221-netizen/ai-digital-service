"""Разведка ниши по карточкам 2ГИС: сколько бизнесов без сайта, какие рейтинги.

Проверяет главный оффер («у вас нет сайта») на живых данных ДО того, как под
нишу пишется код. Стоит один старт актора (~$0.03) плюс $0.0045 за карточку.

Запуск (нужен APIFY_TOKEN в окружении):
    python scripts/probe_niche_2gis.py "Пермь" "ремонт квартир" "мебель на заказ"

Ничего не пишет в БД — только читает и печатает сводку.
"""
from __future__ import annotations

import asyncio
import os
import sys
from collections import Counter
from typing import Any

import httpx

API_BASE = "https://api.apify.com/v2"
ACTOR = "m_mamaev~2gis-places-scraper"
POLL_INTERVAL_S = 5.0
# Потолок на прогон. Разведке нужен объём выборки, а не экономия на спичках,
# но и разгоняться нельзя — старт списывается даже при обрыве.
MAX_CHARGE_USD = 0.50
MAX_ITEMS_PER_QUERY = 30


async def _poll(client: httpx.AsyncClient, run_id: str, headers: dict) -> tuple[str, float]:
    """Дождаться конца прогона. Возвращает (статус, списание)."""
    for _ in range(60):
        await asyncio.sleep(POLL_INTERVAL_S)
        r = await client.get(f"{API_BASE}/actor-runs/{run_id}", headers=headers)
        data = (r.json() or {}).get("data") or {}
        status = data.get("status") or "UNKNOWN"
        charged = float(data.get("usageTotalUsd") or 0.0)
        print(f"  … {status} (${charged:.4f})")
        if status not in ("RUNNING", "READY"):
            return status, charged
    return "TIMEOUT", 0.0


async def fetch(city: str, queries: list[str], token: str) -> list[dict[str, Any]]:
    """Дёрнуть карточки 2ГИС по списку запросов в одном городе."""
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    payload = {
        "query": queries,
        "locationQuery": city,
        "maxItems": MAX_ITEMS_PER_QUERY * len(queries),
        "includeContacts": True,
        "language": "ru",
        "domain": "2gis.ru",
    }
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            f"{API_BASE}/acts/{ACTOR}/runs",
            headers=headers,
            params={"maxTotalChargeUsd": MAX_CHARGE_USD, "timeout": 300},
            json=payload,
        )
        if resp.status_code >= 400:
            print(f"Запуск отбит: HTTP {resp.status_code} {resp.text[:300]}")
            return []
        run_id = ((resp.json() or {}).get("data") or {}).get("id")
        print(f"run_id={run_id}")

        status, charged = await _poll(client, run_id, headers)
        # ABORTED по бюджету — данные уже оплачены, забираем что успели.
        if status not in ("SUCCEEDED", "ABORTED", "TIMED-OUT"):
            print(f"Актор не отдал данные: {status}")
            return []
        items = await client.get(
            f"{API_BASE}/actor-runs/{run_id}/dataset/items",
            headers=headers,
            params={"format": "json", "clean": "true"},
        )
        print(f"Списано ${charged:.4f}, статус {status}")
        return items.json() or []


def _first(value: Any) -> str | None:
    if isinstance(value, list):
        return value[0] if value else None
    return value or None


def report(rows: list[dict[str, Any]]) -> None:
    """Напечатать сводку: главное — доля без сайта."""
    by_query: dict[str, list[dict]] = {}
    for row in rows:
        by_query.setdefault(row.get("searchString") or "?", []).append(row)

    for query, cards in by_query.items():
        no_site = [c for c in cards if not _first(c.get("website"))]
        with_phone = [c for c in cards if c.get("phoneValue")]
        messengers = [c for c in cards if c.get("socials")]
        # Низкий рейтинг при заметном числе отзывов — видимая боль.
        painful = [
            c for c in cards
            if (c.get("totalScore") or 5) < 4.0 and (c.get("reviewsCount") or 0) >= 5
        ]
        total = len(cards)
        print(f"\n{'=' * 70}\nЗАПРОС: {query}   (карточек: {total})")
        if not total:
            continue
        print(f"  БЕЗ САЙТА:        {len(no_site):3} ({len(no_site) * 100 // total}%)  ← главный оффер")
        print(f"  с телефоном:      {len(with_phone):3} ({len(with_phone) * 100 // total}%)")
        print(f"  с мессенджерами:  {len(messengers):3}")
        print(f"  рейтинг <4 и 5+ отзывов: {len(painful)}")

        rubrics = Counter(r for c in cards for r in (c.get("rubrics") or []))
        print(f"  топ-рубрики: {', '.join(f'{k} ({v})' for k, v in rubrics.most_common(5))}")

        print("\n  ── БЕЗ САЙТА, с телефоном (кандидаты на звонок):")
        for c in [c for c in no_site if c.get("phoneValue")][:12]:
            phone = _first(c.get("phoneValue"))
            score = c.get("totalScore")
            reviews = c.get("reviewsCount")
            mark = f" ★{score} ({reviews} отз.)" if score else ""
            print(f"    · {c.get('title', '?')[:45]:45} {phone}{mark}")


async def main() -> None:
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    token = os.environ.get("APIFY_TOKEN")
    if not token:
        print("Нет APIFY_TOKEN в окружении.")
        sys.exit(1)

    city, queries = sys.argv[1], sys.argv[2:]
    print(f"Город: {city}\nЗапросы: {queries}\n")
    rows = await fetch(city, queries, token)
    print(f"\nВсего карточек: {len(rows)}")
    report(rows)


if __name__ == "__main__":
    asyncio.run(main())
