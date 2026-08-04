"""Orchestration слой Hunter — запускается из FastAPI BackgroundTasks.

Содержит:
- make_flush_callback: батчит запись прогресса в hunter_jobs.
- run_hunter_job: фоновая обёртка над run_hunter с try/except/finally.
- sanate_stale_jobs: переводит мёртвые running-job в failed (startup hook).
"""
from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from loguru import logger
from sqlalchemy import update

from backend.agents.hunter.runner import HunterStats, run_hunter
from backend.db import session as _session_module
from backend.db.models import HunterJob


def _stats_to_dict(stats: HunterStats) -> dict[str, Any]:
    return {
        "fetched": stats.fetched,
        "accepted": stats.accepted,
        "rejected_by_icp": stats.rejected_by_icp,
        "errors": stats.errors,
        "enriched": stats.enriched,
        "already_contacted_skipped": stats.already_contacted_skipped,
        "rejection_reasons": dict(stats.rejection_reasons),
        # Sprint 14 telemetry обогащения контактов — UI их показывает
        # («Без email (drop)», «Карантин info@», «Perplexity вызовов»),
        # без сериализации они всегда были 0/пусто.
        "no_email_skipped": stats.no_email_skipped,
        "low_contact_quality": stats.low_contact_quality,
        "perplexity_calls": stats.perplexity_calls,
        "no_email_reasons": dict(stats.no_email_reasons),
        "email_sources": dict(stats.email_sources),
        # Предсуществующий пропуск, найден структурным тестом сериализации:
        # поле копилось в прогоне, но в БД не уезжало.
        "contact_search_total_ms": stats.contact_search_total_ms,
        # Sprint 15 telemetry Reality Check (см. spec §8).
        "site_reality_called": stats.site_reality_called,
        "site_reality_succeeded": stats.site_reality_succeeded,
        "site_reality_skipped": stats.site_reality_skipped,
        "site_reality_failed": stats.site_reality_failed,
        "reality_check_failed_count": stats.reality_check_failed_count,
        "branch_detected_count": stats.branch_detected_count,
        "low_confidence_count": stats.low_confidence_count,
        # Apify (спека 2026-08-04 §7.1). Этот литерал — ручной, забытое поле
        # молча не долетает до UI; регрессия закрыта
        # test_hunter_stats_serialization.
        "apify_batches": stats.apify_batches,
        "apify_lookups": stats.apify_lookups,
        "apify_matched": stats.apify_matched,
        "apify_rejected_match": stats.apify_rejected_match,
        "apify_not_found": stats.apify_not_found,
        "apify_errors": stats.apify_errors,
        "apify_charged_usd": stats.apify_charged_usd,
        "apify_skipped_budget": stats.apify_skipped_budget,
        "apify_skipped_ttl": stats.apify_skipped_ttl,
        "phone_only": stats.phone_only,
    }


def make_flush_callback(
    job_id: uuid.UUID,
    min_items: int = 10,
    min_seconds: float = 5.0,
) -> Callable[[HunterStats], None]:
    """Возвращает callback для on_progress.

    Пишет в БД только если ≥ min_items суммарно обработано с прошлого flush'а
    ИЛИ прошло ≥ min_seconds. force=True игнорирует условия.

    Args:
        job_id: UUID записи HunterJob в БД.
        min_items: минимальное число новых лидов для принудительного flush.
        min_seconds: минимальный интервал между flush'ами по таймеру.

    Returns:
        Callable, принимающий (stats, *, force=False).
    """
    last_flush_time = time.monotonic()
    last_flush_count = 0

    def _flush(stats: HunterStats, *, force: bool = False) -> None:
        nonlocal last_flush_time, last_flush_count
        total_processed = stats.fetched
        items_since_last = total_processed - last_flush_count
        time_since_last = time.monotonic() - last_flush_time
        if not force and items_since_last < min_items and time_since_last < min_seconds:
            return
        try:
            with _session_module.SessionLocal() as session:
                session.execute(
                    update(HunterJob)
                    .where(HunterJob.id == job_id)
                    .values(stats=_stats_to_dict(stats), last_seen_at=datetime.now(timezone.utc))
                )
                session.commit()
            last_flush_time = time.monotonic()
            last_flush_count = total_processed
        except Exception:
            logger.exception("Hunter flush: failed for job_id=%s", job_id)

    return _flush


def run_hunter_job(
    job_id: uuid.UUID,
    okveds: list[str],
    region_kladr: str,
    count_per_okved: int,
    enrich: bool,
    niche_preset_key: str | None = None,
) -> None:
    """Фоновая обёртка над run_hunter — пишет финальный статус в БД.

    Вызывается через FastAPI BackgroundTasks. Не async — внутри
    asyncio.run() для совместимости.

    Args:
        job_id: UUID созданной записи HunterJob.
        okveds: список ОКВЭД-кодов для поиска.
        region_kladr: код региона КЛАДР.
        count_per_okved: максимум лидов на каждый ОКВЭД.
        enrich: запускать ли Researcher после Hunter.
        niche_preset_key: ключ пресета ниши (Sprint 15, опционально).
    """
    flush = make_flush_callback(job_id)
    error_msg: str | None = None
    final_status = "done"
    try:
        stats = asyncio.run(run_hunter(
            okveds=okveds,
            region_kladr=region_kladr,
            count_per_okved=count_per_okved,
            enrich=enrich,
            job_id=job_id,
            on_progress=flush,
            niche_preset_key=niche_preset_key,
        ))
        # Финальный синхронный flush.
        flush(stats, force=True)
    except Exception as e:
        logger.exception("Hunter job %s failed", job_id)
        final_status = "failed"
        error_msg = str(e)[:500]
    finally:
        with _session_module.SessionLocal() as session:
            session.execute(
                update(HunterJob)
                .where(HunterJob.id == job_id)
                .values(
                    status=final_status,
                    finished_at=datetime.now(timezone.utc),
                    error_msg=error_msg,
                )
            )
            session.commit()


def sanate_stale_jobs(stale_after_minutes: int = 2) -> int:
    """Закрыть зависшие running-job'ы на старте FastAPI.

    Если last_seen_at старше N минут — считаем процесс мёртвым.

    Args:
        stale_after_minutes: порог в минутах для признания job мёртвым.

    Returns:
        Количество исправленных строк.
    """
    threshold = datetime.now(timezone.utc) - timedelta(minutes=stale_after_minutes)
    with _session_module.SessionLocal() as session:
        result = session.execute(
            update(HunterJob)
            .where(HunterJob.status == "running")
            .where(HunterJob.last_seen_at < threshold)
            .values(
                status="failed",
                finished_at=datetime.now(timezone.utc),
                error_msg="heartbeat timeout (FastAPI restart while running)",
            )
        )
        session.commit()
        count = result.rowcount or 0
    if count:
        logger.warning("Hunter sanation: %d stale jobs marked as failed", count)
    return count
