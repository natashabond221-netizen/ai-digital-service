"""Dry-run Site Reality Check для проверки агента без записи в БД.

Запуск локально (если есть OPENROUTER_API_KEY в .env):
    python -m scripts.dryrun_site_reality 7707083893 --niche legal

С указанием name+website (когда лид ещё не в БД):
    python -m scripts.dryrun_site_reality 7707083893 \\
        --niche legal --name "АО Юр-Эксперт" --website https://urexpert.example

Запуск в docker-контейнере backend на VPS:
    docker compose -f docker-compose.prod.yml exec -T backend \\
        python -m scripts.dryrun_site_reality 5904370029 --niche legal

Скрипт ТОЛЬКО ЧИТАЕТ из БД и зовёт Perplexity Sonar через OpenRouter.
В БД ничего не пишется. Выводит SiteRealityResult в JSON-формате + краткую
человеко-читаемую сводку (skip_reason, is_matched, confidence, network_type).

Используется для Sprint 15 §9.4 (E2E на боевых данных) и при дебаге
промпта Reality Check.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys

from loguru import logger

from backend.agents.site_reality import check_site_reality
from backend.db.models import Lead
from backend.db.session import SessionLocal


def _load_from_db(inn: str) -> tuple[str | None, str | None] | None:
    """Вернуть (name, website) из Lead, если он есть в БД.

    Returns:
        Tuple (name, website) или None если лид не найден.
        website может быть None — мы возьмём None и попросим юзера передать --website.
    """
    with SessionLocal() as s:
        lead = s.query(Lead).filter(Lead.inn == inn).one_or_none()
        if lead is None:
            return None
        # website хранится прямо в Lead.website (Sprint 14 contact_finder
        # пробрасывает туда найденный сайт).
        return (lead.name, lead.website)


async def _run(inn: str, niche: str, name: str | None, website: str | None) -> int:
    """Прогнать check_site_reality и распечатать результат.

    Returns:
        Exit code: 0 при успехе (skip_reason=None), 1 при skip_reason != None,
        2 при отсутствии данных (нет ИНН в БД и не передали --name/--website).
    """
    if name is None or website is None:
        loaded = _load_from_db(inn)
        if loaded is None:
            logger.error(
                "ИНН {} не найден в БД и не передан через --name/--website",
                inn,
            )
            return 2
        db_name, db_website = loaded
        name = name or db_name
        website = website or db_website
    if not website:
        logger.error(
            "website не удалось определить для ИНН {} (нет в БД и не передан --website)",
            inn,
        )
        return 3

    logger.info(
        "Dry-run: inn={} name='{}' website={} niche={}",
        inn, name, website, niche,
    )
    result = await check_site_reality(
        inn=inn,
        name=name or "",
        website=website,
        niche=niche,
    )

    # JSON-блок (для копирования в memory или в spec).
    print("\n=== Site Reality Check result (JSON) ===")
    print(json.dumps(result.to_enrichment_dict(), ensure_ascii=False, indent=2))

    # Человеко-читаемая сводка.
    print("\n=== Summary ===")
    print(f"elapsed_ms:    {result.elapsed_ms}")
    print(f"prompt_version: {result.prompt_version}")
    print(f"skip_reason:   {result.skip_reason or '(none — success)'}")
    print(f"is_matched:    {result.is_matched}")
    print(f"confidence:    {result.confidence}")
    print(f"network_type:  {result.network_type or '—'}")
    if result.network_type == "branch":
        print(f"branch_of_name: {result.branch_of_name or '—'}")
    if result.evidence:
        print(f"evidence ({len(result.evidence)} цитат):")
        for q in result.evidence:
            print(f'  - "{q}"')

    return 0 if result.skip_reason is None else 1


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Dry-run Site Reality Check для одного ИНН (без записи в БД).",
    )
    parser.add_argument("inn", help="ИНН компании (10 или 12 знаков)")
    parser.add_argument(
        "--niche",
        default="legal",
        help="Идентификатор niche-пресета (legal/manufacturing/wholesale/auto_service/furniture)",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="Название компании (если не передан — берём из БД)",
    )
    parser.add_argument(
        "--website",
        default=None,
        help="URL сайта (если не передан — берём из БД)",
    )
    args = parser.parse_args()

    exit_code = asyncio.run(_run(args.inn, args.niche, args.name, args.website))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
