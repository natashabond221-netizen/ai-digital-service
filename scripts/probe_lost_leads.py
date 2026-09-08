"""Разовая разведка: какие компании Hunter теряет из-за `no_website`.

Повторяет путь Hunter'а (DaData suggest → ICP → поиск контактов), но НИЧЕГО
не пишет в БД — только печатает список. Нужен для задачи 0 спеки
`docs/superpowers/specs/2026-08-04-apify-contact-source-design.md`:
проверить руками в 2ГИС, есть ли карточки у потерянных лидов.

Платных вызовов НЕ делает: `--no-perplexity` (по умолчанию) отключает
единственный платный источник в цепочке. DaData бесплатна в пределах квоты.

Запуск на проде:
    docker exec ai-sdr-backend python -m scripts.probe_lost_leads \\
        --okved 69.10 --region 5000000000000 --count 20

Вывод — таблица потерянных компаний: ИНН, название, город, причина.
"""
from __future__ import annotations

import argparse
import asyncio
from typing import Any

from backend.agents.hunter import contact_finder
from backend.agents.hunter.icp_filter import passes_icp
from backend.agents.hunter.runner import _extract_lead_from_dadata
from backend.sources.dadata import DaDataClient
from backend.core.settings import settings

QUERIES = ("ООО", "ИП", "АО", "ЗАО", "ОАО")


async def _probe_one(
    suggestion: dict[str, Any],
    client: DaDataClient,
    niche: str | None,
    use_perplexity: bool,
) -> dict[str, Any] | None:
    """Прогнать одну компанию. Вернуть строку отчёта либо None, если лид дошёл бы до воронки."""
    lead = _extract_lead_from_dadata(suggestion)
    if not lead or not lead.get("inn"):
        return None

    decision = passes_icp(lead, niche_preset_key=niche)
    if not decision.passed:
        return {
            "inn": lead["inn"],
            "name": lead.get("name") or "",
            "city": lead.get("city") or "",
            "outcome": "rejected_by_icp",
            "detail": ", ".join(decision.reasons)[:60],
        }

    res = await contact_finder.find_contacts(
        inn=lead["inn"],
        name=lead.get("name") or "",
        okved=lead.get("okved"),
        region_kladr=lead.get("region_kladr"),
        website_from_dadata=lead.get("website"),
        emails_from_dadata=lead.get("emails_raw") or [],
    )
    if res.chosen_email:
        return {
            "inn": lead["inn"],
            "name": lead.get("name") or "",
            "city": lead.get("city") or "",
            "outcome": "ok",
            "detail": f"{res.chosen_email} ({res.email_source})",
        }
    return {
        "inn": lead["inn"],
        "name": lead.get("name") or "",
        "city": lead.get("city") or "",
        "outcome": "LOST",
        "detail": res.skip_reason or "unknown",
    }


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--okved", action="append", required=True, help="ОКВЭД, можно повторять")
    ap.add_argument("--region", required=True, help="КЛАДР региона, 13 цифр")
    ap.add_argument("--count", type=int, default=20, help="сколько компаний на запрос к DaData")
    ap.add_argument("--niche", default=None, help="ключ пресета ниши (для ICP)")
    ap.add_argument("--limit", type=int, default=25, help="сколько компаний проверить максимум")
    ap.add_argument(
        "--with-perplexity",
        action="store_true",
        help="разрешить платный шаг Perplexity (по умолчанию выключен)",
    )
    args = ap.parse_args()

    if not settings.dadata_api_key:
        raise SystemExit("DADATA_API_KEY не задан в окружении")

    # Глушим платный источник, чтобы разведка была бесплатной.
    if not args.with_perplexity:
        async def _noop(*a, **kw):
            from backend.sources.llm_contact_search import ContactSearchResult as PResult
            return PResult(inn="", name="", found=False, error="disabled_by_probe")

        contact_finder.llm_contact_search.search_contacts = _noop  # type: ignore[assignment]

    client = DaDataClient(api_key=settings.dadata_api_key)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []

    try:
        for okved in args.okved:
            for q in QUERIES:
                if len(rows) >= args.limit:
                    break
                suggestions = await client.suggest_party(
                    query=q, okved=[okved], region_kladr_id=args.region, count=args.count
                )
                for s in suggestions:
                    if len(rows) >= args.limit:
                        break
                    inn = ((s.get("data") or {}).get("inn")) or ""
                    if not inn or inn in seen:
                        continue
                    seen.add(inn)
                    row = await _probe_one(s, client, args.niche, args.with_perplexity)
                    if row:
                        rows.append(row)
                        print(f"  · {row['outcome']:16} {row['name'][:44]}")
    finally:
        await client.aclose()

    lost = [r for r in rows if r["outcome"] == "LOST"]
    print("\n" + "=" * 96)
    print(f"Проверено: {len(rows)} | потеряно: {len(lost)} | причина у потерянных:")
    reasons: dict[str, int] = {}
    for r in lost:
        reasons[r["detail"]] = reasons.get(r["detail"], 0) + 1
    for k, v in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"    {k}: {v}")

    print("\n" + "=" * 96)
    print("ПОТЕРЯННЫЕ ЛИДЫ — искать эти компании в 2ГИС вручную:\n")
    print(f"{'ИНН':<14} {'Название':<44} {'Город':<20} Причина")
    print("-" * 96)
    for r in lost:
        print(f"{r['inn']:<14} {r['name'][:44]:<44} {r['city'][:20]:<20} {r['detail']}")


if __name__ == "__main__":
    asyncio.run(main())
