"""Контроль трат на Apify: дневной лимит и TTL повторной проверки.

Лимита трат в проекте не существовало ни для одного источника — пишется с нуля
(спека §5.6). Хранилище — агрегат по БД, а не переменная процесса: `run_hunter_job`
крутится в `BackgroundTasks`, и при рестарте контейнера счётчик в памяти обнулился
бы. Сумма берётся из `hunter_jobs.stats['apify_charged_usd']` за последние 24 часа.

Допущение: параллельных прогонов Хантера нет — UI блокирует, API отбивает 409.
Гонок между воркерами при таком режиме не бывает.

TTL (§5.7): `run_hunter` дедуплицирует только внутри прогона, между прогонами по
тем же ОКВЭД+регион придут те же компании. Без TTL мы платили бы за одних и тех же
лидов снова и снова.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from loguru import logger
from sqlalchemy import select

from backend.core.settings import settings
from backend.db import session as _session_module
from backend.db.models import HunterJob, Lead
from backend.sources.apify_places import SOURCE_KEY as APIFY_SOURCE_KEY


def spent_last_24h() -> float:
    """Сколько потрачено на Apify за последние 24 часа по данным БД.

    Учитываются только завершённые/сфлашенные прогоны — в пределах текущего
    прогона счёт ведёт `BudgetGuard` локально.

    Returns:
        Сумма в USD. 0.0, если БД недоступна (fail-soft: лимит не должен
        ронять прогон).
    """
    threshold = datetime.now(timezone.utc) - timedelta(hours=24)
    try:
        with _session_module.SessionLocal() as session:
            rows = session.execute(
                select(HunterJob.stats).where(HunterJob.started_at >= threshold)
            ).scalars().all()
    except Exception:
        logger.exception("apify_budget: не смог посчитать траты за сутки, считаю 0")
        return 0.0

    total = 0.0
    for stats in rows:
        if not isinstance(stats, dict):
            continue
        try:
            total += float(stats.get("apify_charged_usd") or 0.0)
        except (TypeError, ValueError):
            continue
    return total


class BudgetGuard:
    """Дневной лимит трат на один прогон Хантера.

    Агрегат по БД читается один раз на старте прогона; дальше к нему
    прибавляются траты текущего прогона.
    """

    def __init__(self) -> None:
        self._baseline: float | None = None
        self._current_run: float = 0.0

    @property
    def spent_in_run(self) -> float:
        """Потрачено внутри текущего прогона."""
        return self._current_run

    def can_spend(self) -> bool:
        """True, если дневной лимит ещё не исчерпан."""
        if self._baseline is None:
            self._baseline = spent_last_24h()
        return (self._baseline + self._current_run) < settings.apify_daily_budget_usd

    def add_spend(self, usd: float) -> None:
        """Учесть фактическое списание батча."""
        self._current_run += max(float(usd or 0.0), 0.0)


def is_within_recheck_ttl(inn: str) -> bool:
    """True, если этого лида уже проверяли в Apify недавно — платить снова не надо.

    Args:
        inn: ИНН лида.

    Returns:
        True — пропустить лид (свежая проверка есть). False — можно проверять
        (лида нет в БД, блока Apify нет, метка протухла или битая).
    """
    try:
        with _session_module.SessionLocal() as session:
            enrichment = session.execute(
                select(Lead.enrichment).where(Lead.inn == inn)
            ).scalar_one_or_none()
    except Exception:
        logger.exception("apify_budget: TTL-проверка {} упала, проверяю заново", inn)
        return False

    if not isinstance(enrichment, dict):
        return False
    block = (
        ((enrichment.get("contact_search") or {}).get("sources_results") or {})
        .get(APIFY_SOURCE_KEY)
    )
    if not isinstance(block, dict):
        return False
    raw = block.get("fetched_at")
    if not raw:
        return False
    try:
        fetched_at = datetime.fromisoformat(str(raw))
    except ValueError:
        return False
    if fetched_at.tzinfo is None:
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    age = datetime.now(timezone.utc) - fetched_at
    return age < timedelta(days=settings.apify_recheck_ttl_days)
