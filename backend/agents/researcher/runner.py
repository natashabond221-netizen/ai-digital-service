"""
Researcher runner — Sprint 2.

Поток для одного лида (stage=DISCOVERED):

    параллельно:
      http_probe(website)        → digital-следы сайта
      yandex_maps(name, okved)   → рубрики, телефоны, рейтинг (mock)
      hh_ru(name)                → активные вакансии «менеджер по продажам»
      tenchat(inn)               → активность за 30 дней (mock)
    ↓
    cross_validation(okved, yandex.rubrics) → +okved_yandex_match
    ↓
    merge features (Hunter v1 + новые сигналы) → SIGNALS_V2
    ↓
    UPDATE leads SET features, enrichment, weights_version='v2', stage='enriched'

Принципы:
- Источники независимы → asyncio.gather, fail-soft (один источник упал —
  другие отрабатывают; в enrichment пишется error того, кто упал).
- features из Hunter сохраняются — Researcher только дополняет, не перезаписывает
  то, что уже знал Hunter (corp_email, phone_present, okved_high_priority,
  revenue_in_range, employees_in_range).
- digital_fingerprint_hash сохраняется в enrichment — Pain-Mapper использует
  его для инвалидации кэша вердикта (Sprint 2, следующий узел).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from loguru import logger
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from backend.agents.hunter.scorer import compute_score
from backend.agents.hunter.scoring_config import WEIGHTS_VERSION_V2
from backend.agents.researcher.cross_validation import (
    CrossValidationResult,
    validate_okved_against_rubrics,
)
from backend.db.models import Lead, LeadStage
from backend.db.session import SessionLocal
from backend.sources import hh_ru as hh_source
from backend.sources import http_probe as probe_source
from backend.sources import tenchat as tenchat_source
from backend.sources.yandex_maps import (
    YandexMapsResult,
    get_yandex_maps_client,
)

# Параллелизм по лидам: 4 одновременно — щадит hh.ru и сайты SMB,
# но не делает массовый прогон ниже минуты на сотню лидов.
DEFAULT_CONCURRENCY = 4


@dataclass
class ResearcherStats:
    processed: int = 0
    enriched: int = 0
    errors: int = 0
    sites_alive: int = 0
    cross_validation_matches: int = 0
    sales_vacancies_found: int = 0
    contacts_filled_from_site: int = 0


@dataclass
class EnrichmentBundle:
    """Всё, что Researcher собрал по одному лиду."""
    http_probe: dict[str, Any]
    yandex_maps: dict[str, Any]
    hh_ru: dict[str, Any]
    tenchat: dict[str, Any]
    cross_validation: dict[str, Any]
    digital_fingerprint_hash: str
    enriched_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "http_probe": self.http_probe,
            "yandex_maps": self.yandex_maps,
            "hh_ru": self.hh_ru,
            "tenchat": self.tenchat,
            "cross_validation": self.cross_validation,
            "digital_fingerprint_hash": self.digital_fingerprint_hash,
            "enriched_at": self.enriched_at,
        }


# ---------------------------------------------------------------- helpers

def _digital_fingerprint(parts: dict[str, Any]) -> str:
    """SHA256 по сырым данным источников.

    Используется Pain-Mapper-ом для invalidation кэша: если fingerprint
    изменился — digital-следы обновились, вердикт пересчитывается.

    Намеренно НЕ включаем `fetched_at` каждого источника — иначе
    хэш менялся бы при каждом прогоне даже без новых сигналов.
    """
    canonical = json.dumps(
        {
            k: {kk: vv for kk, vv in (v or {}).items() if kk != "fetched_at"}
            for k, v in parts.items()
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _serialize_cross_validation(cv: CrossValidationResult) -> dict[str, Any]:
    return {
        "matched": cv.matched,
        "okved_main": cv.okved_main,
        "matched_rubric": cv.matched_rubric,
        "reason": cv.reason,
    }


def _merge_features(
    hunter_features: dict[str, bool],
    *partial_features: dict[str, bool],
) -> dict[str, bool]:
    """Объединить признаки Hunter (v1) с новыми Researcher (v2).

    Правила:
    - Hunter-признаки сохраняются (corp_email, phone_present, ОКВЭД-признаки).
    - Researcher-признаки накладываются сверху (его источники свежее).
    - Researcher-признак True не «отменяется» None/False из Hunter — но
      Hunter-признаки и не пересекаются с Researcher-признаками по ключам,
      так что коллизий нет (см. _build_features в hunter/runner.py).
    """
    merged: dict[str, bool] = dict(hunter_features or {})
    for partial in partial_features:
        for key, value in partial.items():
            merged[key] = bool(value) or bool(merged.get(key, False))
    return merged


# ---------------------------------------------------------------- per-lead

async def _enrich_one(
    inn: str,
    name: str,
    website: str | None,
    okved_main: str | None,
    address: str | None,
    hunter_features: dict[str, bool],
    current_phone: str | None,
    current_email: str | None,
    stats: ResearcherStats,
) -> None:
    """Обогатить один лид и записать UPDATE в БД.

    Никогда не бросает наружу: все ошибки источников оседают в их `error`-полях.
    """
    yandex_client = get_yandex_maps_client()

    # Фаза 1: Yandex/hh/tenchat параллельно. http_probe выносим отдельно —
    # ему нужен website, а его может дать Yandex (DaData бесплатный тариф
    # website не отдаёт, см. memory/project_sprint2_plan.md).
    yandex_res, hh_res, tenchat_res = await asyncio.gather(
        yandex_client.search_by_company(
            name=name, address=address, inn=inn, okved_main=okved_main
        ),
        hh_source.find_sales_vacancies(name=name),
        tenchat_source.lookup(inn),
        return_exceptions=False,
    )

    # Фаза 2: http_probe по website. Приоритет:
    #   1) Hunter (DaData) → 2) hh.ru employer.site_url → 3) Yandex Maps.
    # hh.ru даёт сайт активно нанимающим компаниям бесплатно, без ключа —
    # это именно наш ICP («открытая вакансия sales» = +20 score).
    effective_website = website or hh_res.employer_site_url or yandex_res.website
    probe_res = await probe_source.probe(effective_website)

    cross = validate_okved_against_rubrics(okved_main, yandex_res.rubrics)

    bundle = EnrichmentBundle(
        http_probe=probe_res.to_dict(),
        yandex_maps=yandex_res.to_dict(),
        hh_ru=hh_res.to_dict(),
        tenchat=tenchat_res.to_dict(),
        cross_validation=_serialize_cross_validation(cross),
        digital_fingerprint_hash="",  # заполним ниже
        enriched_at=datetime.now(timezone.utc).isoformat(),
    )

    # fingerprint считается без enriched_at и без fetched_at каждого источника
    bundle.digital_fingerprint_hash = _digital_fingerprint(
        {
            "http_probe": bundle.http_probe,
            "yandex_maps": bundle.yandex_maps,
            "hh_ru": bundle.hh_ru,
            "tenchat": bundle.tenchat,
            "cross_validation": bundle.cross_validation,
        }
    )

    # Сводим признаки для скоринга
    new_features = _merge_features(
        hunter_features,
        probe_source.http_probe_to_features(probe_res),
        hh_source.hh_ru_to_features(hh_res),
        tenchat_source.tenchat_to_features(tenchat_res),
        {"okved_yandex_match": cross.matched},
    )

    # Обновляем агрегированную статистику до коммита — на отчёт это не влияет
    if probe_res.site_alive:
        stats.sites_alive += 1
    if cross.matched:
        stats.cross_validation_matches += 1
    if hh_res.sales_vacancies_count > 0:
        stats.sales_vacancies_found += 1

    # Контакты: приоритет Hunter (DaData) → http_probe (страница сайта) →
    # hh.ru (HR-контакт из вакансии) → Yandex Maps. HR-контакт — fallback,
    # это «дверь в компанию» через рекрутера, всегда лучше чем None.
    site_phone = probe_res.phones[0] if probe_res.phones else None
    site_email = probe_res.emails[0] if probe_res.emails else None
    hh_phone = hh_res.vacancy_contact_phone
    hh_email = hh_res.vacancy_contact_email
    yandex_phone = yandex_res.phones[0] if yandex_res.phones else None

    final_phone = current_phone or site_phone or hh_phone or yandex_phone
    final_email = current_email or site_email or hh_email
    if (final_phone and not current_phone) or (final_email and not current_email):
        stats.contacts_filled_from_site += 1

    # UPDATE через pg_insert.on_conflict — идемпотентно и сохраняет паттерн Hunter-а
    payload = {
        "inn": inn,
        "name": name,  # обязательное поле, NOT NULL
        "website": effective_website,  # сохраняем то, что дошло до http_probe
        "phone": final_phone,
        "email": final_email,
        "features": new_features,
        "enrichment": bundle.to_dict(),
        "weights_version": WEIGHTS_VERSION_V2,
        "stage": LeadStage.ENRICHED,
    }
    stmt = pg_insert(Lead).values(**payload).on_conflict_do_update(
        index_elements=["inn"],
        set_={
            "website": payload["website"],
            "phone": payload["phone"],
            "email": payload["email"],
            "features": payload["features"],
            "enrichment": payload["enrichment"],
            "weights_version": payload["weights_version"],
            "stage": payload["stage"],
        },
    )

    with SessionLocal() as session:
        session.execute(stmt)
        session.commit()

    score_result = compute_score(new_features, weights_version=WEIGHTS_VERSION_V2)
    logger.info(
        "Researcher enriched: {} {} score={}/{} site_alive={} cv_match={} sales_vac={}",
        inn, name, score_result.score, score_result.max_possible,
        probe_res.site_alive, cross.matched, hh_res.sales_vacancies_count,
    )
    stats.enriched += 1


# ---------------------------------------------------------------- public

async def enrich_lead(inn: str) -> bool:
    """Обогатить один лид по ИНН. Удобно для CLI и тестов.

    Returns:
        True если лид найден и обогащён.
    """
    with SessionLocal() as session:
        lead = session.get(Lead, inn)
        if lead is None:
            logger.warning("Researcher: лид {} не найден", inn)
            return False
        snapshot = (
            lead.inn, lead.name, lead.website, lead.okved_main, lead.address,
            dict(lead.features or {}), lead.phone, lead.email,
        )

    stats = ResearcherStats()
    stats.processed = 1
    try:
        await _enrich_one(*snapshot, stats=stats)
    except Exception:  # noqa: BLE001
        stats.errors += 1
        logger.exception("Researcher: ошибка на {}", inn)
        return False
    return True


async def run_researcher(
    stages: tuple[LeadStage, ...] = (LeadStage.DISCOVERED,),
    limit: int = 100,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> ResearcherStats:
    """Массовый прогон по лидам в указанных стадиях.

    По умолчанию обрабатывает только DISCOVERED — Hunter положил, Researcher
    обогатил. Если нужен ре-инрич — передать stages=(ENRICHED,).
    """
    stats = ResearcherStats()
    sem = asyncio.Semaphore(concurrency)

    with SessionLocal() as session:
        rows = session.execute(
            select(Lead).where(Lead.stage.in_(stages)).limit(limit)
        ).scalars().all()
        snapshots = [
            (
                lead.inn, lead.name, lead.website, lead.okved_main, lead.address,
                dict(lead.features or {}), lead.phone, lead.email,
            )
            for lead in rows
        ]

    stats.processed = len(snapshots)
    if not snapshots:
        logger.info("Researcher: нет лидов в стадиях {}", [s.value for s in stages])
        return stats

    async def _bounded(snapshot: tuple) -> None:
        async with sem:
            try:
                await _enrich_one(*snapshot, stats=stats)
            except Exception:  # noqa: BLE001 — изолируем падение одного лида
                stats.errors += 1
                logger.exception("Researcher: ошибка на {}", snapshot[0])

    await asyncio.gather(*(_bounded(s) for s in snapshots))

    logger.info(
        "Researcher завершён: processed={} enriched={} errors={} "
        "sites_alive={} cv_matches={} sales_vac={} contacts_from_site={}",
        stats.processed, stats.enriched, stats.errors,
        stats.sites_alive, stats.cross_validation_matches, stats.sales_vacancies_found,
        stats.contacts_filled_from_site,
    )
    return stats


# ---------------------------------------------------------------- CLI

if __name__ == "__main__":
    """Запуск из CLI: python -m backend.agents.researcher.runner [INN]"""
    import sys

    if len(sys.argv) > 1:
        inn = sys.argv[1]
        ok = asyncio.run(enrich_lead(inn))
        sys.exit(0 if ok else 1)
    else:
        asyncio.run(run_researcher())
